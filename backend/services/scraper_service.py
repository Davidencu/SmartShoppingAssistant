"""
Scraper service.

Caching: downloaded pages live in ONE place, the Supabase `scrape_cache` table
(24 h). `scrape_urls` reads it with a single batch query, only the misses are
downloaded, and fresh pages are written back in the background. Per-shop
shipping/return policy info is cached by `shop_policy_cache`.

ScraperScheduler — asyncio.PriorityQueue-backed worker pool.
                  P1 (user request) → processed immediately, no delay.
                  P5 (background refresh) → 3 s between scrapes = polite,
                  server-friendly rate that avoids IP bans.
                  Tiebreaker: monotonic sequence number keeps same-priority
                  requests FIFO and prevents asyncio from ever comparing
                  Future objects (which are not orderable).

Fetch strategy: curl_cffi (Chrome fingerprint) → residential proxy fallback →
Internet Archive ghost layer. No Cloudflare Worker Swarm.
"""
import asyncio
import hashlib
import json as _json
import logging
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from enum import IntEnum
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urljoin, urlparse
from urllib.parse import quote

from bs4 import BeautifulSoup
from curl_cffi.requests import Session

from services import page_type, shop_policy_cache
from services.jsonld_service import extract_bs4_facts, extract_jsonld_facts


logger = logging.getLogger(__name__)

# Dedicated I/O thread pool for scraping — larger than the default executor
# (min(32, cpu+4)=8 on 4-core machines) since all work is network I/O.
# 20 threads ≈ peak Tavily result count; threads sleep on sockets, not CPU.
_scrape_executor = ThreadPoolExecutor(max_workers=20, thread_name_prefix="scraper-io")

_CONNECT_TIMEOUT = 5    # ruthless: drop hung niche sites immediately, move on
_READ_TIMEOUT    = 10   # seconds to receive first byte after connect (direct)
_TIMEOUT         = _CONNECT_TIMEOUT + _READ_TIMEOUT  # asyncio hard cap
_GHOST_READ_TIMEOUT = 8  # Wayback Machine hangs indefinitely for never-archived URLs
# Residential proxy peers are real home/mobile connections — they need more time.
_PROXY_CONNECT_TIMEOUT = 8  # longer TCP setup through the proxy peer chain
_PROXY_READ_TIMEOUT    = 15  # heavy pages (eMAG 3 MB+) take longer over residential hop

# Diverse Chrome/Edge fingerprints — each has a different TLS JA3 hash.
# Domain is hashed → consistent profile per domain (same browser across
# cache misses) while distributing traffic across profiles globally.
_BROWSER_PROFILES: list[Any] = [
    "chrome131",   # Dec 2024 — newest
    "chrome124",   # Apr 2024
    "chrome120",   # Dec 2023
    "chrome116",   # Aug 2023
    "chrome110",   # Feb 2023
    "edge101",     # Apr 2022 — Chromium engine, distinct TLS profile
]

# Curated per-domain profile overrides — bypass the hash for known sites
# where empirical testing shows a specific fingerprint works best.
# Safari profiles slip through Amazon / Walmart WAFs better than Chrome
# because their bot-detection is heavily tuned to Chrome fingerprints.
# Romanian retailers work reliably on recent Chrome versions.
_DOMAIN_PROFILE_OVERRIDES: dict[str, Any] = {
    # ── Romanian e-commerce ──────────────────────────────────────────────
    "emag.ro":          "chrome120",
    "pcgarage.ro":      "safari17_0",
    "altex.ro":         "chrome116",
    "flanco.ro":        "chrome124",
    "cel.ro":           "chrome120",
    "elefant.ro":       "chrome116",
    "dedeman.ro":       "chrome120",
    # ── Amazon (all regions) — Safari slips through Chrome-tuned WAF ─────
    "amazon.com":       "safari17_0",
    "amazon.de":        "safari17_0",
    "amazon.co.uk":     "safari17_0",
    "amazon.fr":        "safari17_0",
    "amazon.it":        "safari17_0",
    "amazon.es":        "safari17_0",
    "amazon.pl":        "safari17_0",
    "amazon.nl":        "safari17_0",
    "amazon.se":        "safari17_0",
    # ── Other heavily protected global retailers ──────────────────────────
    "walmart.com":      "safari17_0",
    "bestbuy.com":      "edge101",
    "newegg.com":       "chrome124",
    "bhphotovideo.com": "chrome120",
    # ── German / Austrian ────────────────────────────────────────────────
    "otto.de":          "chrome120",
    "mediamarkt.de":    "chrome116",
    "saturn.de":        "chrome116",
    "mediamarkt.at":    "chrome116",
    # ── French ────────────────────────────────────────────────────────────
    "fnac.com":         "chrome120",
    "cdiscount.com":    "chrome116",
    "darty.com":        "chrome120",
    "boulanger.com":    "chrome120",
    # ── UK ────────────────────────────────────────────────────────────────
    "argos.co.uk":      "chrome124",
    "johnlewis.com":    "edge101",
    "currys.co.uk":     "chrome120",
    # ── Spanish ───────────────────────────────────────────────────────────
    "pccomponentes.com": "chrome120",
    "mediamarkt.es":    "chrome116",
    # ── Polish ────────────────────────────────────────────────────────────
    "allegro.pl":       "chrome120",
    "mediaexpert.pl":   "chrome116",
    "neonet.pl":        "chrome120",
    # ── Italian ───────────────────────────────────────────────────────────
    "mediaworld.it":    "chrome116",
    "unieuro.it":       "chrome120",
}

def _proxy_required(domain: str) -> bool:
    """Return True when this domain must go straight to the residential proxy.
    Reads from retailers_service (DB-backed, TTL-cached) so the list is managed
    in Supabase instead of in code. Falls back to a hardcoded set when the DB
    is unavailable (cold start, network error)."""
    from services import retailers_service  # lazy to avoid circular import at module load
    return retailers_service.requires_proxy(domain) or domain in _proxy_required_domains

# ── Residential Proxy ─────────────────────────────────────────────────────
# Optional IPRoyal (or compatible) residential proxy.  Used lazily:
# _fetch_direct_sync tries a free direct connection first; the proxy is only
# activated when the direct attempt fails (403/429/soft-block).  Domains that
# fail once are remembered in _proxy_required_domains so future fetches skip
# the wasted direct attempt and go straight to the proxy.
_proxy_url: str = ""   # "http://user:pass@host:port" — empty = no proxy
_proxy_host: str = ""
_proxy_port: str = ""
_proxy_username: str = ""
_proxy_password: str = ""

# In-memory learner: domains where a direct attempt has already failed this
# session.  Seeded from Supabase hostile_domains table on startup so learned
# knowledge survives Railway deployments.
_proxy_required_domains: set[str] = set()

# ── Step 1: Supabase scrape cache (24 h TTL) ─────────────────────────────────

_DB_CACHE_TTL_HOURS = 24

def _db_cache_put(url: str, result: dict) -> None:
    """
    Upsert a successful scrape result into Supabase scrape_cache.
    Only caches pages that produced real markdown (not blocked/empty responses).
    Runs in a daemon thread so it never adds latency to the caller.
    """
    if not result.get("markdown"):
        return
    try:
        from services.supabase_service import get_supabase_admin
        get_supabase_admin().table("scrape_cache").upsert({
            "url": url,
            "markdown": result.get("markdown", ""),
            "jsonld": result.get("jsonld") or {},
            "shipping_policy_url": result.get("shipping_policy_url"),
            "return_policy_text": result.get("return_policy_text"),
        }).execute()
        logger.debug("[DB-CACHE] saved %s (%d chars)", url, len(result.get("markdown", "")))
    except Exception as exc:
        logger.debug("[DB-CACHE] put error for %s: %s", url, exc)


def _db_cache_put_bg(url: str, result: dict) -> None:
    """Fire-and-forget wrapper: Supabase write runs in a daemon thread."""
    threading.Thread(target=_db_cache_put, args=(url, result), daemon=True).start()


def _db_cache_get_many(urls: list[str]) -> dict[str, dict]:
    """
    One Supabase query for all URLs: returns {url: cached_result} for every page
    scraped less than 24 h ago. Any DB error returns {} (graceful degradation:
    everything is simply downloaded live).
    """
    if not urls:
        return {}
    try:
        from services.supabase_service import get_supabase_admin
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=_DB_CACHE_TTL_HOURS)).isoformat()
        res = (
            get_supabase_admin()
            .table("scrape_cache")
            .select("url, markdown, jsonld, shipping_policy_url, return_policy_text")
            .in_("url", urls)
            .gte("scraped_at", cutoff)
            .execute()
        )
        hits = {row["url"]: row for row in (res.data or []) if row.get("markdown")}
        logger.debug("[DB-CACHE] %d/%d URLs served from scrape_cache", len(hits), len(urls))
        return hits
    except Exception as exc:
        logger.debug("[DB-CACHE] batch get error: %s", exc)
        return {}


# ── Hostile-domain persistence ────────────────────────────────────────────────

def _flag_domain_hostile(domain: str) -> None:
    """
    Mark a domain as proxy-required:
      1. Add to in-memory set immediately (takes effect for the rest of the session).
      2. Persist to Supabase hostile_domains so the label survives server restarts.
    """
    _proxy_required_domains.add(domain)
    logger.info("[PROXY] [LEARNER] %s → proxy-required (flagged hostile)", domain)

    def _persist() -> None:
        try:
            from services.supabase_service import get_supabase_admin
            get_supabase_admin().table("hostile_domains").upsert({
                "domain": domain,
                "flagged_at": datetime.now(timezone.utc).isoformat(),
            }).execute()
        except Exception:
            pass  # in-memory flag is already set; DB write is best-effort

    threading.Thread(target=_persist, daemon=True).start()


def _load_hostile_domains() -> None:
    """
    Seed retailers_service cache + _proxy_required_domains from Supabase on startup.
    retailers_service is now the authoritative source; _proxy_required_domains
    only augments it with runtime-learned hostile domains.
    Fails silently on first deploy (table may not exist yet).
    """
    try:
        from services import retailers_service
        retailers_service.preload()  # warms the TTL cache from supported_retailers
    except Exception as exc:
        logger.debug("[PROXY] retailers_service preload failed (first deploy?): %s", exc)


def _init_proxy() -> None:
    """Load residential proxy settings and seed hostile-domain learner."""
    global _proxy_url, _proxy_host, _proxy_port, _proxy_username, _proxy_password
    try:
        from core.config import settings
        host = (settings.proxy_host or "").strip()
        port = (settings.proxy_port or "").strip()
        user = (settings.proxy_username or "").strip()
        pwd  = (settings.proxy_password or "").strip()
        if host and port and user and pwd:
            _proxy_url = f"http://{user}:{pwd}@{host}:{port}"
            _proxy_host, _proxy_port, _proxy_username, _proxy_password = host, port, user, pwd
            logger.info("[PROXY] residential proxy configured: %s:%s", host, port)
        else:
            logger.debug("[PROXY] no residential proxy configured")
    except Exception as exc:
        logger.warning("[PROXY] could not load proxy config: %s", exc)

    _load_hostile_domains()


# Accept-Language matched to the site's TLD so regional firewalls
# see a geographically plausible browser locale.
_TLD_LOCALE: dict[str, str] = {
    "ro": "ro-RO,ro;q=0.9,en-US;q=0.8,en;q=0.7",
    "de": "de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7",
    "fr": "fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7",
    "es": "es-ES,es;q=0.9,en-US;q=0.8,en;q=0.7",
    "it": "it-IT,it;q=0.9,en-US;q=0.8,en;q=0.7",
    "pl": "pl-PL,pl;q=0.9,en-US;q=0.8,en;q=0.7",
    "nl": "nl-NL,nl;q=0.9,en-US;q=0.8,en;q=0.7",
    "pt": "pt-PT,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "hu": "hu-HU,hu;q=0.9,en-US;q=0.8,en;q=0.7",
    "cz": "cs-CZ,cs;q=0.9,en-US;q=0.8,en;q=0.7",
    "se": "sv-SE,sv;q=0.9,en-US;q=0.8,en;q=0.7",
    "no": "nb-NO,nb;q=0.9,en-US;q=0.8,en;q=0.7",
    "dk": "da-DK,da;q=0.9,en-US;q=0.8,en;q=0.7",
    "uk": "en-GB,en;q=0.9,en-US;q=0.8",
    "au": "en-AU,en;q=0.9,en-US;q=0.8",
    "ca": "en-CA,en;q=0.9,en-US;q=0.8",
    "jp": "ja-JP,ja;q=0.9,en-US;q=0.8,en;q=0.7",
    "kr": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    "br": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "mx": "es-MX,es;q=0.9,en-US;q=0.8,en;q=0.7",
    "in": "en-IN,en;q=0.9,hi;q=0.8",
    "com": "en-US,en;q=0.9",
}


def _profile_for_domain(domain: str) -> Any:
    """
    Return the browser profile for a domain.
    Curated overrides take priority (empirically chosen per retailer).
    Unknown domains fall back to a deterministic hash assignment so the
    same domain always gets the same fingerprint across requests.
    """
    if domain in _DOMAIN_PROFILE_OVERRIDES:
        return _DOMAIN_PROFILE_OVERRIDES[domain]
    h = int(hashlib.md5(domain.encode(), usedforsecurity=False).hexdigest(), 16)
    return _BROWSER_PROFILES[h % len(_BROWSER_PROFILES)]


def _origin_referer(url: str) -> str:
    """
    Return the site's own origin as the Referer (same-origin navigation).
    Looks like a user who landed on the homepage and clicked a product link.
    A static google.com referer on deep pagination URLs is a WAF red flag
    because Google Search never links to page-3 of internal category results.
    """
    m = re.match(r"(https?://[^/]+)", url)
    return m.group(1) + "/" if m else url


def _headers_for_url(url: str) -> dict[str, str]:
    """Browser-matching headers: locale from TLD + same-origin referer."""
    tld = _extract_domain(url).rsplit(".", 1)[-1].lower()
    locale = _TLD_LOCALE.get(tld, "en-US,en;q=0.9")
    return {
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,"
            "image/avif,image/webp,image/apng,*/*;q=0.8,"
            "application/signed-exchange;v=b3;q=0.7"
        ),
        "Accept-Language": locale,
        "Referer": _origin_referer(url),
        "Upgrade-Insecure-Requests": "1",
    }


# Priority levels

class Priority(IntEnum):
    P1_USER_REQUEST  = 1   # Direct user search — no delay, immediate processing
    P2_RETRY         = 2   # Failed URL being retried
    P3_PREFETCH      = 3   # Speculative cache warm-up
    P4_CACHE_REFRESH = 4   # Refreshing near-expiry cached results
    P5_BACKGROUND    = 5   # Background stock-data refresh — most polite to servers

# Seconds to sleep AFTER completing a scrape at the given priority level.
# P1 is instant; P5 waits 3 s between each request — prevents IP bans for
# low-urgency work without slowing down real users at all.
_PRIORITY_DELAYS: dict[int, float] = {
    Priority.P1_USER_REQUEST:  0.0,
    Priority.P2_RETRY:         0.5,
    Priority.P3_PREFETCH:      1.0,
    Priority.P4_CACHE_REFRESH: 2.0,
    Priority.P5_BACKGROUND:    3.0,
}





































_SHIPPING_KEYWORDS = [
    "shipping", "delivery", "livrare", "transport", "versand", "livraison",
    "expedition", "envio", "frete", "spedizione", "bezorging",
    "shipping-policy", "delivery-info", "delivery-policy",
]

_RETURN_KEYWORDS = [
    "return", "refund", "retur", "ramburs", "retour", "rückgabe",
    "reembolso", "reso", "terugsturen", "exchange", "cancellation",
]


def _extract_domain(url: str) -> str:
    m = re.search(r"(?:https?://)?(?:www\.)?([^/]+)", url)
    return m.group(1).lower() if m else ""


def _find_policy_links(html: str, base_url: str) -> tuple[str | None, str | None]:
    """
    Scan all links checking both href and anchor text for shipping and return
    policy pages on the same domain. Returns (shipping_url, return_url).
    """
    base_domain = _extract_domain(base_url)
    soup = BeautifulSoup(html, "html.parser")
    shipping_url: str | None = None
    return_url: str | None = None

    for a_tag in soup.find_all("a", href=True):
        href = a_tag["href"]
        combined = (href + " " + a_tag.get_text(strip=True)).lower()
        full = urljoin(base_url, href)
        if _extract_domain(full) != base_domain or full == base_url:
            continue
        if shipping_url is None and any(kw in combined for kw in _SHIPPING_KEYWORDS):
            shipping_url = full
        if return_url is None and any(kw in combined for kw in _RETURN_KEYWORDS):
            return_url = full
        if shipping_url and return_url:
            break

    return shipping_url, return_url


# ── Text extraction ───────────────────────────────────────────────────────

def _extract_text_bs4(html: str) -> str:
    """
    BS4 product-page text extraction.
    Removes boilerplate (nav/footer/scripts) and returns the full body text
    so Gemini sees spec tables, review excerpts, and feature bullets.
    """
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        return ""
    for noise in soup(["script", "style", "nav", "footer", "header", "aside",
                       "noscript", "iframe", "svg"]):
        noise.decompose()
    # Strip form internals but keep enabled button text — disabled buttons signal OOS
    # and must be dropped so Gemini doesn't misread a greyed-out "Add to Cart" as
    # an active checkout path.
    for form in soup.find_all("form"):
        valid_buttons = []
        for b in form.find_all(["button", "input"]):
            if b.has_attr("disabled") or "disabled" in b.get("class", []):
                continue
            valid_buttons.append(b.get_text(" ", strip=True))
        form.replace_with(soup.new_string(" ".join(valid_buttons)))
    body = soup.body or soup
    text = body.get_text("\n", strip=True)
    return re.sub(r"\n{3,}", "\n\n", text)[:50_000]


# ── URL shape heuristics ──────────────────────────────────────────────────────

_CAT_PATH_RE = re.compile(
    r"/(?:"
    r"cat|category|categorie|kategorie|kategori|kategoria|"
    r"collections|catalog|catalogo|catalogue|katalog|catalogus|wholesale|"
    r"search|cauta|cautare|recherche|suche|buscar|busqueda|ricerca|szukaj|zoeken|sok|sog|"
    r"filter|filtru|filtre|filtro|filtr|szuro|"
    r"blog|news|about|terms|privacy|contact|help|faq|support|press|careers|"
    r"account|login|logout|wishlist|sitemap|"
    r"best-sellers?|stores|zgbs|live|"   # Amazon best-sellers grids, brand stores, live video
    r"manual|manuals|instruction|instructions|datasheet|datasheets|handbook|handbooks|"
    r"download|downloads|firmware|driver|drivers|software|"
    r"compare|comparison|versus|"
    r"c"                     # /c/category-name prefix (bb-shop.ro, etc.)
    r")(?:/|$|\?)",
    re.IGNORECASE
)

# File extensions that signal a non-HTML document (PDF manual, firmware zip, image, etc.)
_JUNK_EXTENSIONS_RE = re.compile(
    r"\.(?:pdf|doc|docx|xls|xlsx|ppt|pptx|csv|zip|rar|7z|tar|gz|"
    r"xml|txt|rtf|odt|ods|odp|"
    r"jpg|jpeg|png|gif|webp|svg|ico|bmp|tiff|"
    r"mp4|mp3|avi|mov|wmv|flv|mkv|webm|"
    r"exe|msi|apk|dmg|iso)(?:[?#]|$)",
    re.IGNORECASE,
)

_PRODUCT_KEYWORDS = re.compile(
    r"(?:"
    r"biciclet|bike|rucsac|backpack|ceas|watch|laptop|notebook|pantof|shoes|adidas|"
    r"parfum|perfume|cosmetic|makeup|crem|cream|serum|"
    r"caine|dog|pisic|cat|hrana|food|pet|"
    r"carte|book|joc|game|boardgame|"
    r"telefon|phone|tv|televizor|monitor|audio|mobil"
    r")", 
    re.IGNORECASE
)

_CAT_PARAM_RE = re.compile(
    r"[?&](?:category|cat|department|brand|sort|filter|page|p|offset|from|"
    r"q|query|search|tag|type|collection|gender|keywords)=",
    re.IGNORECASE,
)

# App store and platform-download hosts — never contain buyable products
_JUNK_HOSTS: frozenset[str] = frozenset({
    "apps.apple.com",
    "play.google.com",
    "appgallery.huawei.com",
})
_SKU_RE = re.compile(
    r"[-/](?:[A-Z]{1,4}-?\d{4,}|\d{6,}|[a-z]{2,8}-\d{3,})(?:/|$|\?)",
    re.IGNORECASE,
)

# Common e-commerce CMS product path prefixes — always followed by a product identifier.
# Covers Shopify (/products/slug), WooCommerce (/product/slug), eMAG (/pd/CODE),
# and Romanian retail sites that use /p/{numeric-id} (dedeman.ro, altex.ro style).
_CMS_PRODUCT_PATH_RE = re.compile(
    r"(?:"
    r"/(?:products?|items?|pd|pdp|dp)/[^/\s?#]+"
    r"|/p/\d{4,}"
    r")(?:/|$|\?)",
    re.IGNORECASE,
)

# Active buy-action button text in multiple languages.
# Matched only against non-disabled elements so greyed-out "Add to Cart" doesn't count.
_BUY_BUTTON_TEXT_RE = re.compile(
    r"(?:"
    # English
    r"add\s+to\s+(?:cart|bag|basket|trolley)|buy\s+now|order\s+now|buy\s+it\s+now|"
    r"add\s+to\s+bag|shop\s+now|purchase|place\s+order|checkout\s+now|"
    # Romanian
    r"adaug[aă]\s*(?:în\s*)?co[șs]|cump[aă]r[aă]\s*acum|în\s*co[șs]|"
    # German
    r"in\s+den\s+warenkorb|jetzt\s+kaufen|"
    # French
    r"ajouter\s+au\s+panier|acheter\s+maintenant|"
    # Spanish / Portuguese
    r"a[ñn]adir\s+al\s+carrito|comprar\s+ahora|adicionar\s+ao\s+carrinho|comprar\s+agora|"
    # Italian
    r"aggiungi\s+al\s+carrello|acquista\s+ora|"
    # Polish
    r"dodaj\s+do\s+koszyka|kup\s+teraz|"
    # Dutch
    r"toevoegen\s+aan\s+winkelwagen|koop\s+nu"
    r")",
    re.IGNORECASE,
)


def _has_active_buy_button(html: str) -> bool:
    """Return True if the page has at least one non-disabled buy-action element."""
    if not html:
        return False
    try:
        soup = BeautifulSoup(html, "lxml")
        for tag in soup.find_all(["button", "input", "a", "div", "span"]):
            if tag.has_attr("disabled"):
                continue
            if "disabled" in tag.get("class", []):
                continue
            if tag.get("aria-disabled", "").lower() == "true":
                continue
            if _BUY_BUTTON_TEXT_RE.search(tag.get_text(" ", strip=True)):
                return True
        return False
    except Exception:
        return False


def is_likely_product_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        host = parsed.hostname or ""
        path = parsed.path.strip("/")
        segments = [s for s in path.split("/") if s]
        depth = len(segments)

        if depth == 0:
            return False

        # Block app-store and platform-download hosts — no buyable products.
        if any(host == junk or host.endswith("." + junk) for junk in _JUNK_HOSTS):
            return False

        # Block non-HTML documents (PDFs, firmware zips, images, etc.).
        if _JUNK_EXTENSIONS_RE.search(path):
            return False

        # RULE 0: CMS product path prefix — evaluated before the negative filter.
        # /products/slug, /product/slug, /pd/CODE, /pdp/CODE, /dp/ASIN, /p/{4+digits}.
        # These are exclusive product-page signals in every major e-commerce CMS; no
        # category URL uses them. Checking first lets sites like B&H (/c/product/ID/slug)
        # pass even though their /c/ namespace would otherwise trip the negative filter.
        if _CMS_PRODUCT_PATH_RE.search(url):
            logger.info("[GATEKEEPER] Allowed via CMS product prefix: %s", url)
            return True

        # RULE 1: Negative Filter (hard block).
        # Category/filter/search URLs are rejected even when they contain
        # numeric IDs — e.g. eMAG /filter/...v-12746936/c would otherwise
        # be rescued by the SKU pattern below.
        if _CAT_PATH_RE.search(url) or _CAT_PARAM_RE.search(url):
            return False

        # RULE 2: SKU Rescue — only for URLs that already passed the negative filter.
        if _SKU_RE.search(url):
            logger.info("[GATEKEEPER] Allowed via SKU match: %s", url)
            return True

        # RULE 3: Depth analysis.
        # Any depth-2+ URL whose last segment is >= 5 chars is treated as a product page.
        # Threshold lowered from > 10 to >= 5 to capture short WooCommerce/Shopify slugs
        # (e.g. /rings/pearl, /rochii/rosie). Common non-product prefixes (blog, about, etc.)
        # are already blocked by the extended _CAT_PATH_RE above.
        if depth >= 2 and len(segments[-1]) >= 5:
            # A two-word slug with no digit ("casti-telefon", "audio-technica",
            # "laptop-gaming") is almost always a category or brand listing. Real
            # product slugs carry a model number or three or more words.
            last_tokens = [t for t in re.split(r"[-_]", segments[-1]) if t]
            if len(last_tokens) == 2 and not any(ch.isdigit() for ch in segments[-1]):
                return False
            logger.info("[GATEKEEPER] Allowed via standard depth+length: %s", url)
            return True

        if depth == 1 and any(char.isdigit() for char in segments[0]):
            logger.info("[GATEKEEPER] Allowed via depth-1 numeric ID: %s", url)
            return True

        # RULE 4: Niche keyword bypass (depth-1).
        # Requires either 3+ hyphen-tokens (specificity: brand/model/descriptor) OR a
        # digit (model number / version). This blocks generic noun-noun category roots
        # like /notebook-laptop or /laptop-laptopuri (2 tokens, no digit) while keeping
        # real product slugs like /laptop-gaming-ieftin (3 tokens) or /iphone-15 (digit).
        if depth == 1 and _PRODUCT_KEYWORDS.search(segments[0]):
            kw_tokens = [t for t in re.split(r"[-_]", segments[0]) if len(t) >= 2]
            if len(kw_tokens) >= 3 or any(ch.isdigit() for ch in segments[0]):
                logger.info("[GATEKEEPER] Allowed via Niche Keyword Pass: %s", url)
                return True

        # RULE 4b: Long descriptive depth-1 slug.
        # Catches niche boutique slugs like /vanilla-sunset-candle or /cana-pictata-manual
        # that have 3+ hyphen-separated tokens totalling >= 17 chars. Avoids false
        # positives from very short slugs or single-token pagination IDs.
        if depth == 1:
            tokens = [t for t in re.split(r"[-_]", segments[0]) if len(t) >= 2]
            if len(tokens) >= 3 and len(segments[0]) >= 17:
                logger.info("[GATEKEEPER] Allowed via long multi-word slug: %s", url)
                return True

        return False
    except Exception:
        return True


def _is_strong_product_url(url: str) -> bool:
    """
    Stricter than is_likely_product_url: used for links found INSIDE a page, where
    navigation and footer links are mixed with real products. Needs a product path
    prefix (/pd/, /product/, /p/1234) or an id/SKU in the URL.
    """
    if _JUNK_EXTENSIONS_RE.search(urlparse(url).path):
        return False
    if _CMS_PRODUCT_PATH_RE.search(url):
        return True
    return bool(_SKU_RE.search(url)) and is_likely_product_url(url)


def is_cloudflare_challenge(html_content: str, status_code: int) -> bool:
    """Detect a Cloudflare waiting room or JS challenge page (returns 200 or 503)."""
    if status_code == 503:
        return True
    if not html_content:
        return False
    challenge_markers = [
        "<title>Just a moment...</title>",
        "cf-turnstile",
        "cf-browser-verification",
        "window._cf_chl_opt",
    ]
    return any(marker in html_content for marker in challenge_markers)


def is_valid_product_page(html: str) -> bool:
    """
    Detect SPA shells and WAF honeypot pages that return HTTP 200 but carry no
    product data.  A real e-commerce page always has at least one of:
      - JSON-LD structured data
      - __NEXT_DATA__ (Next.js SSR hydration)
      - __INITIAL_STATE__ / __nuxt (Vue/Nuxt)
      - More than 15 KB of raw HTML (enough for meaningful BS4 extraction)
    Anything under 5 KB is definitively an empty shell.
    """
    size = len(html)
    if size < 5_000:
        return False
    if size < 15_000:
        has_jsonld    = "application/ld+json" in html
        has_next_data = "__NEXT_DATA__" in html
        has_vue_state = "__INITIAL_STATE__" in html or "__nuxt" in html.lower()
        return has_jsonld or has_next_data or has_vue_state
    return True


# ── __NEXT_DATA__ logistics extraction ───────────────────────────────────

_NEXT_LOGISTICS_KEYS: frozenset[str] = frozenset({
    "delivery", "shipping", "freight", "transport", "livrare",
    "deliveryoptions", "shippingoptions", "deliverytime",
    "deliveryfee", "shippingfee", "shippingcost", "shippingrate",
})


def _dig_hydration(obj: Any, facts: dict, depth: int) -> None:
    """Recursively walk Next.js hydration JSON for logistics signals."""
    if depth > 6 or not isinstance(obj, (dict, list)):
        return
    if isinstance(obj, list):
        for item in obj[:20]:
            _dig_hydration(item, facts, depth + 1)
        return
    for key, val in obj.items():
        k = key.lower().replace("_", "").replace("-", "")
        if k in _NEXT_LOGISTICS_KEYS:
            if isinstance(val, (int, float)) and "shipping_cost" not in facts:
                facts["shipping_cost"] = float(val)
            elif isinstance(val, dict):
                cost = val.get("cost") or val.get("price") or val.get("fee") or val.get("amount")
                if cost is not None and "shipping_cost" not in facts:
                    try:
                        facts["shipping_cost"] = float(str(cost).replace(",", "."))
                    except (ValueError, TypeError):
                        pass
                days = val.get("days") or val.get("estimatedDays") or val.get("minDays")
                if days is not None and "delivery_days" not in facts:
                    facts["delivery_days"] = str(days)
        _dig_hydration(val, facts, depth + 1)


def _extract_next_data_logistics(html: str) -> dict:
    """
    Pull delivery/shipping data from the Next.js __NEXT_DATA__ hydration blob.
    React/Next.js storefronts embed the full server-side state here — including
    deliveryOptions, shippingFee, estimatedDays — before any API call fires.
    Zero extra network requests: the data is already in the initial HTML.
    """
    m = re.search(
        r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>([\s\S]*?)</script>',
        html, re.IGNORECASE,
    )
    if not m:
        return {}
    try:
        data = _json.loads(m.group(1))
    except Exception:
        return {}
    facts: dict = {}
    _dig_hydration(data, facts, depth=0)
    return facts


def _fetch_policy_bg(domain: str, html: str, base_url: str) -> None:
    """
    Fetch return/shipping policy pages in a daemon thread so _parse_html returns
    immediately without waiting for a second HTTP round-trip.
    Stores the result in shop_policy_cache once the fetch completes.
    """
    shipping_url, return_url = _find_policy_links(html, base_url)
    return_text: str | None = None
    if return_url:
        try:
            _pol_proxies = _proxies() if _proxy_required(domain) else None
            with Session(impersonate=_profile_for_domain(domain)) as rs:
                rr = rs.get(
                    return_url,
                    timeout=10,
                    headers=_headers_for_url(return_url),
                    proxies=_pol_proxies,
                )
                if rr.status_code == 200:
                    return_text = _extract_text_bs4(rr.text) or None
        except Exception as exc:
            logger.debug("[SCRAPER] return policy fetch failed for %s: %s", return_url, exc)
    shop_policy_cache.put_policy(domain, shipping_url, return_text)
    if shipping_url:
        logger.info("[SCRAPER] shipping policy URL found for %s: %s", domain, shipping_url)
    if return_text:
        logger.info("[SCRAPER] return policy fetched for %s (%d chars)", domain, len(return_text))


# Scraper core (synchronous, runs in thread pool)

def _parse_html(url: str, html: str) -> dict:
    """
    Extract structured facts from already-fetched HTML.
    JSON-LD wins on key conflict with BS4 heuristics.
    Logistics data is merged from JSON-LD shippingDetails and __NEXT_DATA__.
    Policy pages are fetched once per domain and cached in shop_policy_cache.
    """
    if not html:
        return {"url": url, "markdown": "", "jsonld": {}, "has_buy_button": False, "shipping_policy_url": None, "return_policy_text": None}

    # JSON-LD fills gaps from BS4, but visual OOS signals win over stale JSON-LD cache.
    # Mid-market sites cache HTML (including JSON-LD) for hours; the dynamic frontend
    # injects real-time stock state that BS4 reads from visible text — that reading
    # must override a "InStock" declaration frozen in a server-side cache.
    bs4_facts = extract_bs4_facts(html)
    jsonld_facts = extract_jsonld_facts(html)
    jsonld = {**bs4_facts, **jsonld_facts}
    if bs4_facts.get("availability") == "Out of Stock":
        jsonld["availability"] = "Out of Stock"

    # Merge logistics from __NEXT_DATA__ hydration (JSON-LD still wins on conflict).
    for k, v in _extract_next_data_logistics(html).items():
        if k not in jsonld:
            jsonld[k] = v

    # Is this ONE product, or a listing / marketing page? Stored inside `jsonld`
    # so it is saved to scrape_cache with the page (no extra column needed).
    kind = page_type.classify_page(html, has_price=jsonld.get("price") is not None)
    jsonld["page_type"] = kind
    if kind == page_type.LISTING:
        jsonld["listing_links"] = page_type.listing_links(html, url, _is_strong_product_url)

    # BS4 text extraction
    markdown = _extract_text_bs4(html)
    has_buy_button = _has_active_buy_button(html)

    # Two-hop: find shipping + return policy pages once per domain.
    # Policy fetch runs in a daemon thread so _parse_html returns immediately
    # without blocking on a second HTTP request. The first product from a new
    # domain returns None for policy fields; subsequent ones hit the cache.
    domain = _extract_domain(url)
    if shop_policy_cache.reserve(domain):
        threading.Thread(
            target=_fetch_policy_bg,
            args=(domain, html, url),
            daemon=True,
        ).start()

    cached = shop_policy_cache.get(domain)
    return {
        "url": url,
        "markdown": markdown,
        "jsonld": jsonld,
        "has_buy_button": has_buy_button,
        "shipping_policy_url": cached.get("shipping_url"),
        "return_policy_text": cached.get("return_text"),
    }


def _proxies() -> dict | None:
    """Return a curl_cffi-compatible proxies dict when a residential proxy is configured."""
    if not _proxy_url:
        return None
    return {"http": _proxy_url, "https": _proxy_url}


_TLD_TO_PROXY_COUNTRY = {"uk": "gb"}  # IPRoyal uses ISO codes; the UK's TLD is not its ISO code


def _country_for_url(url: str) -> str:
    """Map a URL's TLD to the 2-letter ISO country code used by the residential proxy."""
    tld = _extract_domain(url).rsplit(".", 1)[-1].lower()
    if tld in ("com", "net", "org", "io", "co", "eu"):
        return "us"
    return _TLD_TO_PROXY_COUNTRY.get(tld, tld)


def _build_proxy_url(country: str) -> str:
    """
    Build a proxy URL with a fresh exit IP for one request.

    IPRoyal takes the targeting parameters in the PASSWORD:
        user : base-password_country-XX_session-YYYYYYYY_lifetime-10m  @ host:port
    Any country/session already stored in PROXY_PASSWORD is cut off, so every
    request gets its own country and session instead of reusing one exit IP.
    """
    base_password = _proxy_password.split("_country-", 1)[0]
    session_id = "".join(random.choices("abcdefghijklmnopqrstuvwxyz0123456789", k=8))
    password = f"{base_password}_country-{country}_session-{session_id}_lifetime-10m"
    return (
        f"http://{quote(_proxy_username, safe='')}:{quote(password, safe='')}"
        f"@{_proxy_host}:{_proxy_port}"
    )


def _proxy_fetch(target_url: str, target_country: str) -> tuple[str | None, str]:
    """
    Fetch a page through the residential proxy.

    Returns (html, reason). html is None on failure and `reason` says why
    ("not_configured", "http_407", "http_403", "timeout", ...). On success the
    reason is "ok".
    """
    if not (_proxy_host and _proxy_port and _proxy_username and _proxy_password):
        return None, "not_configured"

    proxy_url = _build_proxy_url(target_country)
    try:
        with Session(impersonate="chrome120") as s:
            resp = s.get(
                target_url,
                proxies={"http": proxy_url, "https": proxy_url},
                timeout=(_PROXY_CONNECT_TIMEOUT, _PROXY_READ_TIMEOUT),
                headers=_headers_for_url(target_url),
            )
    except Exception as exc:
        text = str(exc).lower()
        reason = "timeout" if ("timeout" in text or "timed out" in text) else "network_error"
        logger.warning("[PROXY] %s (%s) %s — %s", reason, target_country, target_url, exc)
        return None, reason

    if resp.status_code == 200:
        return resp.text, "ok"
    logger.warning("[PROXY] HTTP %d (%s) %s", resp.status_code, target_country, target_url)
    return None, f"http_{resp.status_code}"


def fetch_via_residential_proxy(target_url: str, target_country: str) -> str | None:
    """
    Fetch a URL through a location-matched residential proxy with a fresh
    session (new exit IP) and a Chrome TLS fingerprint.

    Returns raw HTML on HTTP 200, None on any error or non-200 status.
    The caller is responsible for running is_cloudflare_challenge() on the result.
    """
    html, _reason = _proxy_fetch(target_url, target_country)
    return html


def _fetch_direct_sync(url: str, domain: str) -> dict:
    """
    Lazy-proxy curl_cffi fetch — two-attempt waterfall:

    Attempt 1 — Free direct connection (no proxy).
        Skipped for domains already known to require a proxy (hard-coded
        _HARD_DOMAINS or runtime-learned _proxy_required_domains).
    Attempt 2 — Residential proxy escalation.
        Activated on any failure from attempt 1: 429, 403/503, or a
        soft-block (valid HTTP 200 but empty/challenge page).  When a
        domain is escalated for the first time it is added to
        _proxy_required_domains so future calls skip the wasted direct hop.
        If no proxy is configured, marks the result as blocked immediately.
    """
    profile = _profile_for_domain(domain)
    headers = _headers_for_url(url)

    # Domains that are known-hostile skip the free direct attempt entirely.
    proxy_required = _proxy_required(domain)

    html = ""
    escalate = proxy_required  # hostile domains go straight to proxy

    # ── Attempt 1: free direct (skipped for known-hostile domains) ─────────
    if not escalate:
        try:
            with Session(impersonate=profile) as s:
                resp = s.get(url, timeout=(_CONNECT_TIMEOUT, _READ_TIMEOUT), headers=headers)
            if resp.status_code == 200:
                html = resp.text or ""
                if is_cloudflare_challenge(html, 200):
                    logger.warning("[FETCH-FAIL] cloudflare_challenge (direct, HTTP 200) %s", url)
                    html = ""
                    escalate = True
                elif not is_valid_product_page(html):
                    logger.warning("[FETCH-FAIL] empty_html (direct, %d chars) %s", len(html), url)
                    html = ""
                    escalate = True
                # else: valid page — no escalation needed
            elif resp.status_code in (429, 403, 503):
                if is_cloudflare_challenge("", resp.status_code):
                    logger.warning("[FETCH-FAIL] cloudflare_challenge (direct, HTTP %d) %s", resp.status_code, url)
                elif resp.status_code == 429:
                    logger.warning("[FETCH-FAIL] 429_rate_limit (direct) %s", url)
                elif resp.status_code == 403:
                    logger.warning("[FETCH-FAIL] 403_forbidden (direct) %s", url)
                else:
                    logger.warning("[FETCH-FAIL] HTTP_%d (direct) %s", resp.status_code, url)
                escalate = True
            else:
                logger.warning("[FETCH-FAIL] HTTP_%d (direct) %s", resp.status_code, url)
                # Non-retriable status (404, 410, …) — mark blocked, skip proxy
                result = _parse_html(url, "")
                result["_blocked"] = True
                return result
        except Exception as exc:
            exc_str = str(exc).lower()
            if "timeout" in exc_str or "timed out" in exc_str:
                logger.warning("[FETCH-FAIL] timeout (direct) %s — %s", url, exc)
            else:
                logger.warning("[FETCH-FAIL] network_error (direct) %s — %s", url, exc)
            escalate = True

    # ── Attempt 2: residential proxy ───────────────────────────────────────
    cf_challenge = False
    blocked = False
    if escalate:
        if not _proxy_url:
            # No proxy configured — nothing left to try.
            result = _parse_html(url, "")
            result["_blocked"] = True
            return result

        if not proxy_required:
            # First failure — flag domain and add a short delay between the
            # failed direct attempt and the proxy attempt to avoid WAF pattern.
            _flag_domain_hostile(domain)
            delay = random.uniform(0.5, 1.5)
            logger.debug("[SCRAPER] proxy escalation (first failure) for %s (%.1fs delay)", url, delay)
            time.sleep(delay)
        # Pre-known hostile: no direct attempt was made, so no delay needed.

        # chrome120 bypasses DataDome (Decathlon, SportsDirect, etc.); country-matched
        # session ID routes through a residential IP in the target market.
        country = _country_for_url(url)
        html, proxy_reason = _proxy_fetch(url, country)
        html = html or ""
        if not html:
            logger.warning("[FETCH-FAIL] proxy_%s %s", proxy_reason, url)
            blocked = True
        elif is_cloudflare_challenge(html, 200):
            logger.warning("[FETCH-FAIL] cloudflare_challenge (proxy) %s", url)
            html = ""
            cf_challenge = True
            blocked = True
        elif not is_valid_product_page(html):
            logger.warning("[FETCH-FAIL] empty_html (proxy, %d chars) %s", len(html), url)
            html = ""
            blocked = True

    result = _parse_html(url, html)
    if not blocked and not cf_challenge:
        logger.info(
            "[WATERFALL] Success 200 OK via %s: %s",
            "proxy" if escalate else "direct", url,
        )
    if cf_challenge:
        result["_cf_challenge"] = True
    if blocked:
        result["_blocked"] = True
    return result





def _fetch_ghost_layer_sync(url: str) -> dict:
    """
    Step 5 — Ghost Layer: Internet Archive (Wayback Machine).
    Free public archival snapshots that include JSON-LD structured data embedded
    in the static HTML — extraction works without live JS execution.
    Used only after Steps 3 and 4 both fail.

    Note: Google Web Cache was shut down in early 2024 and has been removed.
    Bing cache (cc.bingj.com) was also removed — DNS does not resolve from this host.
    """
    ghost_headers = {
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }

    # ── Internet Archive (Wayback Machine) ───────────────────────────────
    archive_url = f"https://web.archive.org/web/{url}"
    try:
        with Session(impersonate="chrome131") as s:
            resp = s.get(archive_url, timeout=_GHOST_READ_TIMEOUT, headers=ghost_headers)
            if resp.status_code == 200 and len(resp.text) > 500:
                logger.info("[GHOST] Archive hit for %s", url)
                return _parse_html(url, resp.text)
    except Exception as exc:
        logger.debug("[GHOST] Archive error for %s: %s", url, exc)

    logger.warning("[GHOST] all cache sources exhausted for %s", url)
    return {"url": url, "markdown": "", "jsonld": {}}


def _fetch_one_sync(url: str) -> dict:
    """
    2-step live-fetch waterfall (the cache is checked earlier, in scrape_urls).

    Step 1 — curl_cffi direct (Chrome fingerprint) with lazy residential proxy
             escalation for hostile domains.
    Step 2 — Ghost Layer (Internet Archive): free last resort; extracts JSON-LD
             from archival snapshots when the live page is fully blocked.
    Successful results are written to scrape_cache in the background.
    """
    domain = _extract_domain(url)

    # ── Step 1: curl_cffi (direct → proxy escalation handled inside) ─────────
    logger.debug("[WATERFALL] curl_cffi → %s", url)
    result = _fetch_direct_sync(url, domain)
    if not result.get("_blocked"):
        _db_cache_put_bg(url, result)
        return result

    # ── Step 2: Ghost Layer ───────────────────────────────────────────────────
    if result.get("_cf_challenge"):
        logger.info("[WATERFALL] CF challenge — skipping ghost layer for %s", url)
        return result
    logger.info("[WATERFALL] live fetch blocked — ghost layer → %s", url)
    result = _fetch_ghost_layer_sync(url)
    if result.get("markdown"):
        _db_cache_put_bg(url, result)
    return result


# Priority-queue scrape scheduler

class ScraperScheduler:
    """
    Min-heap priority queue that dispatches URL scrapes to a fixed worker pool.

    Queue item format: (priority: int, seq: int, url: str, future: Future)
    - priority  — lower number = processed first (P1 before P5)
    - seq       — monotonic counter used as tiebreaker; ensures FIFO within
                  the same priority level AND prevents Python from ever needing
                  to compare Future objects (which would raise TypeError).
    - future    — resolved by the worker with the scrape result dict

    Anti-ban mechanism: each worker sleeps _PRIORITY_DELAYS[priority] seconds
    AFTER completing a scrape.  P1 (0 s) is instant; P5 (3 s) is polite.
    High-priority items still jump ahead in the queue even while a worker is
    sleeping on a low-priority task, because other workers remain available.
    """

    def __init__(self, num_workers: int = 5):
        self._queue: asyncio.PriorityQueue = asyncio.PriorityQueue()
        self._seq = 0
        self._num_workers = num_workers
        self._started = False

    # Lazy startup (requires a running event loop)

    async def _ensure_started(self) -> None:
        # No await between check and set — safe from asyncio re-entrancy
        if self._started:
            return
        self._started = True
        for _ in range(self._num_workers):
            asyncio.create_task(self._worker())

    # Worker loop

    async def _worker(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            priority, _seq, url, future = await self._queue.get()
            try:
                # Polite delay for low-priority work
                delay = _PRIORITY_DELAYS.get(priority, 0.0)
                if delay > 0:
                    await asyncio.sleep(delay)

                result = await asyncio.wait_for(
                    loop.run_in_executor(_scrape_executor, _fetch_one_sync, url),
                    timeout=_TIMEOUT + 5,
                )

                logger.debug(
                    "[SCHEDULER] scraped %s (p%d, %d chars)",
                    url, priority, len(result.get("markdown", "")),
                )
                if not future.done():
                    future.set_result(result)

            except Exception as exc:
                logger.warning("[SCHEDULER] worker error for %s: %s", url, exc)
                if not future.done():
                    future.set_result({"url": url, "markdown": "", "jsonld": {}})
            finally:
                self._queue.task_done()

    # Public API

    async def submit(self, url: str, priority: int) -> asyncio.Future:
        """Enqueue a URL for scraping and return an asyncio.Future for its result."""
        await self._ensure_started()

        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()

        self._seq += 1
        await self._queue.put((priority, self._seq, url, future))
        return future



# Module-level scheduler — workers start lazily on first request.
# 12 workers matches peak Tavily URL count (20 urls ÷ 12 ≈ 2 batches vs 4 with 5 workers).
_scheduler = ScraperScheduler(num_workers=12)

# Load proxy config + hostile-domain list at import time (no-op if vars are empty)
_init_proxy()


# Public API

async def scrape_urls(
    urls: list[str],
    priority: int = Priority.P1_USER_REQUEST,
    on_done: Callable[[str, int, int], Awaitable[None]] | None = None,
    use_cache: bool = True,
) -> list[dict]:
    """
    Parallel scrape via curl_cffi (Chrome fingerprint).
    Blasts all Tavily URLs simultaneously; results feed _pick_contenders
    which cuts the list to the top 10 before Gemini scoring.

    priority — use Priority.P1_USER_REQUEST for live searches (default),
               Priority.P5_BACKGROUND for background/refresh tasks.
    on_done  — optional async callback(url, done_count, total) fired as each
               URL resolves; use this to stream real-time progress to the client.
    use_cache — False skips the 24 h scrape_cache and always downloads the page
               (the catalog uses this to re-check price and stock).
    Returns [{"url": "...", "markdown": "...", "jsonld": {...}}].
    """
    if not urls:
        return []

    # Gatekeeper pass first so the batch DB query only covers real PDPs.
    filtered_urls: list[str] = []
    for url in urls:
        if not is_likely_product_url(url):
            logger.info("[GATEKEEPER] dropping junk URL before scrape: %s", url)
        else:
            filtered_urls.append(url)

    if not filtered_urls:
        return []

    # One Supabase query for all URLs. Hits are used as-is; only misses are
    # downloaded live (and written back to scrape_cache by _fetch_one_sync).
    loop = asyncio.get_running_loop()
    cached = (
        await loop.run_in_executor(_scrape_executor, _db_cache_get_many, filtered_urls)
        if use_cache else {}
    )

    futures = []
    for url in filtered_urls:
        if url in cached:
            ready: asyncio.Future = loop.create_future()
            ready.set_result(cached[url])
            futures.append(ready)
        else:
            futures.append(await _scheduler.submit(url, priority))
    total = len(futures)

    if on_done is None:
        return list(await asyncio.gather(*futures))

    # Process completions as they arrive so the caller can stream live progress.
    results: list[dict] = []
    done_count = 0
    for coro in asyncio.as_completed(futures):
        result = await coro
        done_count += 1
        await on_done(result.get("url", ""), done_count, total)
        results.append(result)
    return results
