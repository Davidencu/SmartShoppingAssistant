"""
Product catalog (Supabase tables from migration 013).

  catalog_products       one row per real product (Google product id, title, image, GTIN)
  catalog_offers         one row per product per shop page (direct URL, price, stock)
  catalog_price_history  a row each time an offer's price or stock changes
  catalog_queries        search queries that already have catalog entries

All functions here are synchronous database calls: call them through
run_in_threadpool from async code. Every function fails soft (returns an empty
result) so a missing migration or a database error sends the search back to the
scraper pipeline instead of breaking it.
"""
import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from services.supabase_service import get_supabase_admin

logger = logging.getLogger(__name__)

_MAX_FAILS = 3   # consecutive failed re-checks before an offer is switched off


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _parse_ts(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


# ── Query keys ───────────────────────────────────────────────────────────────

_BUDGET_RE = re.compile(
    r"\b(?:sub|pana\s+(?:in|la)|max(?:im)?|under|up\s+to|below|less\s+than)?\s*"
    r"\d[\d.,\s]*\s*(?:lei|ron|eur|euro|euros|usd|dollars?|gbp|€|\$|£)\b",
    re.IGNORECASE,
)


def normalize_query(text: str) -> str:
    """Standard form of a search query: lower case, no diacritics, no budget words
    and no filler. 'Căști ANC sub 800 lei' and 'casti anc' give the same key."""
    t = unicodedata.normalize("NFKD", (text or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = _BUDGET_RE.sub(" ", t)
    t = re.sub(r"\bbuy\b", " ", t)
    t = re.sub(r"[^a-z0-9\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def country_key(country: str | None) -> str:
    return (country or "").strip().lower()


def _vec(embedding: list[float]) -> str:
    return "[" + ",".join(str(v) for v in embedding) + "]"


# ── Queries ──────────────────────────────────────────────────────────────────

def find_query(
    query_key: str, embedding: list[float] | None, country: str, max_age_hours: int,
    threshold: float = 0.92,
) -> Optional[dict]:
    """A recent catalog query with the same key, or the same meaning (embedding)."""
    sb = get_supabase_admin()
    c = country_key(country)
    cutoff = _iso(_now() - timedelta(hours=max_age_hours))
    try:
        res = (
            sb.table("catalog_queries").select("id, query_key, product_ids, fetched_at")
            .eq("query_key", query_key).eq("country", c).gte("fetched_at", cutoff).limit(1)
            .execute()
        )
        if res.data:
            return res.data[0]
        if embedding:
            res = sb.rpc("match_catalog_query", {
                "query_vec": _vec(embedding), "p_country": c,
                "p_threshold": threshold, "p_max_age_hours": max_age_hours,
            }).execute()
            if res.data:
                return res.data[0]
    except Exception as exc:
        logger.warning("[CATALOG] query lookup failed (is migration 013 applied?): %s", exc)
    return None


def touch_query(query_id: str) -> None:
    try:
        sb = get_supabase_admin()
        row = sb.table("catalog_queries").select("hits").eq("id", query_id).execute().data
        hits = (row[0]["hits"] if row else 0) + 1
        sb.table("catalog_queries").update(
            {"hits": hits, "last_used": _iso(_now())}
        ).eq("id", query_id).execute()
    except Exception as exc:
        logger.debug("[CATALOG] touch_query failed: %s", exc)


# ── Reading products and offers ──────────────────────────────────────────────

def get_catalog_items(product_ids: list[str]) -> list[dict]:
    """Active offers of the given products, each with its product attached:
    [{"offer": {...}, "product": {...}}]."""
    if not product_ids:
        return []
    sb = get_supabase_admin()
    try:
        products = {
            p["id"]: p for p in (
                sb.table("catalog_products").select("*").in_("id", product_ids).execute().data or []
            )
        }
        offers = (
            sb.table("catalog_offers").select("*").in_("product_id", product_ids)
            .eq("active", True).execute().data or []
        )
    except Exception as exc:
        logger.warning("[CATALOG] read failed: %s", exc)
        return []
    return [{"offer": o, "product": products[o["product_id"]]} for o in offers if o["product_id"] in products]


def stale_items(items: list[dict], stale_after_hours: int) -> list[dict]:
    """Items whose offer was last checked on the shop page too long ago (or never)."""
    cutoff = _now() - timedelta(hours=stale_after_hours)
    out = []
    for it in items:
        o = it["offer"]
        checked = _parse_ts(o.get("last_checked"))
        if not o.get("verified") or checked is None or checked < cutoff:
            out.append(it)
    return out


def mark_shown(offer_ids: list[str]) -> None:
    if not offer_ids:
        return
    try:
        get_supabase_admin().table("catalog_offers").update(
            {"last_shown": _iso(_now())}
        ).in_("id", offer_ids).execute()
    except Exception as exc:
        logger.debug("[CATALOG] mark_shown failed: %s", exc)


def due_offers(limit: int, after_hours: int) -> list[dict]:
    """Offers not checked for `after_hours`, most recently shown first, then oldest check."""
    cutoff = _iso(_now() - timedelta(hours=after_hours))
    try:
        res = (
            get_supabase_admin().table("catalog_offers").select("*")
            .eq("active", True).lt("last_checked", cutoff)
            .order("last_shown", desc=True, nullsfirst=False)
            .order("last_checked").limit(limit).execute()
        )
        return res.data or []
    except Exception as exc:
        logger.warning("[CATALOG] due_offers failed: %s", exc)
        return []


# ── Writing discoveries ──────────────────────────────────────────────────────

def _history_row(offer_id: str, price, currency, availability) -> dict:
    return {"offer_id": offer_id, "price": price, "currency": currency, "availability": availability}


def save_discovery(
    query_key: str, country: str, embedding: list[float] | None, items: list[dict],
) -> list[str]:
    """Store products and offers found for a new query and remember the query.

    items: [{"product": {google_product_id, title, image_url, category},
             "offers": [{url, domain, shop_name, price, currency, rating, review_count}]}]
    Returns the product ids saved. Empty list when nothing could be stored."""
    sb = get_supabase_admin()
    product_ids: list[str] = []
    try:
        for item in items:
            p = item["product"]
            row = sb.table("catalog_products").upsert(
                {
                    "google_product_id": p.get("google_product_id"),
                    "title": p["title"], "image_url": p.get("image_url"),
                    "category": p.get("category"), "updated_at": _iso(_now()),
                },
                on_conflict="google_product_id",
            ).execute().data
            if not row:
                continue
            pid = row[0]["id"]
            product_ids.append(pid)
            for o in item["offers"]:
                existing = sb.table("catalog_offers").select("id").eq("url", o["url"]).execute().data
                saved = sb.table("catalog_offers").upsert(
                    {
                        "product_id": pid, "url": o["url"], "domain": o["domain"],
                        "shop_name": o.get("shop_name"), "price": o.get("price"),
                        "currency": o.get("currency"), "rating": o.get("rating"),
                        "review_count": o.get("review_count"),
                        "source": "serpapi", "verified": False,
                        "last_checked": _iso(_now()), "active": True, "fail_count": 0,
                    },
                    on_conflict="url",
                ).execute().data
                if saved and not existing and o.get("price") is not None:
                    sb.table("catalog_price_history").insert(
                        _history_row(saved[0]["id"], o.get("price"), o.get("currency"), None)
                    ).execute()
        if product_ids:
            sb.table("catalog_queries").upsert(
                {
                    "query_key": query_key, "country": country_key(country),
                    "embedding": _vec(embedding) if embedding else None,
                    "product_ids": product_ids, "fetched_at": _iso(_now()),
                    "last_used": _iso(_now()),
                },
                on_conflict="query_key,country",
            ).execute()
    except Exception as exc:
        logger.warning("[CATALOG] save_discovery failed (is migration 013 applied?): %s", exc)
        return []
    logger.info("[CATALOG] saved %d product(s) for query %r", len(product_ids), query_key)
    return product_ids


# ── Applying fresh page data ─────────────────────────────────────────────────

def _page_ok(page: dict) -> bool:
    facts = page.get("jsonld") or {}
    return (
        len(page.get("markdown") or "") > 200
        and not page.get("_blocked")
        and facts.get("page_type") not in ("listing", "other")
    )


def parse_rating(raw: Any) -> tuple[Optional[float], int]:
    """'4.6/5 (312 reviews)' → (4.6, 312)."""
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*/\s*5(?:\s*\((\d[\d.,\s]*)\s*review)?", str(raw or ""))
    if not m:
        return None, 0
    try:
        rating = float(m.group(1).replace(",", "."))
    except ValueError:
        return None, 0
    count = int(re.sub(r"\D", "", m.group(2))) if m.group(2) else 0
    return rating, count


def apply_pages(offers: list[dict], pages: list[dict]) -> dict:
    """Update offers from freshly scraped pages.

    A readable product page makes the offer `verified` with the page's own price,
    stock and facts, and a price-history row is written when price or stock changed.
    A failed page adds to `fail_count`; after _MAX_FAILS failures the offer is switched off.
    Returns {"updated": n, "failed": n, "price_changes": n}."""
    by_url = {p.get("url"): p for p in pages}
    sb = get_supabase_admin()
    stats = {"updated": 0, "failed": 0, "price_changes": 0}
    for o in offers:
        page = by_url.get(o["url"])
        try:
            if page is not None and _page_ok(page):
                facts = {k: v for k, v in (page.get("jsonld") or {}).items() if k != "listing_links"}
                facts["_has_buy_button"] = bool(page.get("has_buy_button"))
                price = facts.get("price", o.get("price"))
                currency = facts.get("currency") or o.get("currency")
                availability = facts.get("availability")
                rating, count = parse_rating(facts.get("rating"))
                update = {
                    "price": price, "currency": currency, "availability": availability,
                    "facts": facts, "source": "page", "verified": True,
                    "last_checked": _iso(_now()), "fail_count": 0,
                }
                if rating is not None:
                    update["rating"], update["review_count"] = rating, count
                sb.table("catalog_offers").update(update).eq("id", o["id"]).execute()
                changed = (
                    not o.get("verified")
                    or _differs(o.get("price"), price)
                    or (o.get("availability") or None) != (availability or None)
                )
                if changed:
                    sb.table("catalog_price_history").insert(
                        _history_row(o["id"], price, currency, availability)
                    ).execute()
                    if o.get("verified") and _differs(o.get("price"), price):
                        stats["price_changes"] += 1
                if facts.get("gtin") or facts.get("mpn"):
                    sb.table("catalog_products").update(
                        {k: facts[k] for k in ("gtin", "mpn") if facts.get(k)}
                    ).eq("id", o["product_id"]).execute()
                stats["updated"] += 1
            else:
                fails = int(o.get("fail_count") or 0) + 1
                sb.table("catalog_offers").update({
                    "fail_count": fails, "last_checked": _iso(_now()),
                    "active": fails < _MAX_FAILS,
                }).eq("id", o["id"]).execute()
                stats["failed"] += 1
        except Exception as exc:
            logger.warning("[CATALOG] apply_pages failed for %s: %s", o.get("url"), exc)
    return stats


def _differs(a: Any, b: Any) -> bool:
    try:
        return abs(float(a) - float(b)) > 0.005
    except (TypeError, ValueError):
        return a != b


# ── Catalog rows → scoring records ───────────────────────────────────────────

def item_to_record(item: dict) -> dict:
    """Turn a catalog offer into the record shape the ranking code expects.

    Verified offers carry the facts read from the shop page. Unverified ones (the
    page could not be read) carry the price and rating Google listed and are marked
    `_unverified` so the answer can say so."""
    o, p = item["offer"], item["product"]
    facts = dict(o.get("facts") or {})
    verified = bool(o.get("verified"))
    buy_button = bool(facts.pop("_has_buy_button", False))
    facts.setdefault("name", p.get("title"))
    if o.get("price") is not None:
        facts["price"] = float(o["price"])
    if o.get("currency"):
        facts["currency"] = o["currency"]
    if o.get("availability"):
        facts["availability"] = o["availability"]
    if not facts.get("rating") and o.get("rating"):
        facts["rating"] = f"{float(o['rating']):g}/5 ({int(o.get('review_count') or 0)} reviews)"
    if not facts.get("image") and p.get("image_url"):
        facts["image"] = p["image_url"]
    facts["page_type"] = "product"
    return {
        "url": o["url"], "title": p.get("title") or "", "markdown": "", "jsonld": facts,
        # Verified: what the page showed. Unverified: Google lists it for sale.
        "has_buy_button": buy_button or not verified,
        "_catalog": True, "_unverified": not verified, "_offer_id": o["id"],
    }
