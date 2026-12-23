"""
Catalog data flow (no FastAPI code here, so it can be tested and run from a job):

  discover()        1 SerpApi search + a few product lookups → products with direct shop links
  verify_items()    scrape those shop pages and store the real price/stock in the catalog
  refresh_items()   re-check given offers (always downloads the page, never the 24 h cache)
  refresh_due_once()  the background job body: re-check the oldest offers

SerpApi is only used to find NEW products. Known products are kept up to date with
the scraper, which costs no API calls.
"""
import asyncio
import logging
import re
import statistics
from typing import Optional
from urllib.parse import urlparse

from core.config import settings
from services import catalog_service, scoring_service, scraper_service, serpapi_service

logger = logging.getLogger(__name__)

_CURRENCY_HINTS = (("ron", "RON"), ("lei", "RON"), ("€", "EUR"), ("eur", "EUR"),
                   ("£", "GBP"), ("gbp", "GBP"), ("$", "USD"), ("usd", "USD"),
                   ("pln", "PLN"), ("zł", "PLN"), ("huf", "HUF"), ("ft", "HUF"))
_COUNTRY_CURRENCY = {"ro": "RON", "de": "EUR", "fr": "EUR", "it": "EUR", "es": "EUR",
                     "nl": "EUR", "at": "EUR", "pl": "PLN", "hu": "HUF", "gb": "GBP", "uk": "GBP"}


def currency_from_price(price_text: str | None, country_iso: str) -> str:
    """Currency of a Google price string ('1.299,00 RON', '€12.50'), else the country's."""
    t = (price_text or "").lower()
    for hint, code in _CURRENCY_HINTS:
        if hint in t:
            return code
    return _COUNTRY_CURRENCY.get(country_iso.lower(), "USD")


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def match_domain(url: str, allowed: set[str]) -> Optional[str]:
    """The supported shop domain a URL belongs to, or None."""
    h = host_of(url)
    return next((d for d in allowed if h == d or h.endswith("." + d)), None)


def _has_direct_link(link: str | None) -> bool:
    return bool(link) and "google." not in host_of(link)


def pick_products(
    results: list[dict], budget_max: Optional[float], budget_currency: Optional[str],
    country_iso: str, limit: int,
) -> list[dict]:
    """Choose which Google results get a (paid) product lookup.

    Only results that can be looked up are considered. Prices far from the typical
    price are dropped, as are products above the budget. Well-reviewed products go
    first, the rest follow in Google's order."""
    usable = [x for x in results if x.get("immersive_product_page_token") and x.get("title")]
    prices = [x["extracted_price"] for x in usable if x.get("extracted_price")]
    med = statistics.median(prices) if prices else None

    def fine(x: dict) -> bool:
        p = x.get("extracted_price")
        if med and p and (p > med * 5 or p < med / 8):
            return False
        if budget_max and p and budget_currency:
            if currency_from_price(x.get("price"), country_iso) == budget_currency.upper() \
                    and p > budget_max * 1.5:
                return False
        return True

    usable = [x for x in usable if fine(x)]

    def rank(x: dict) -> float:
        if not x.get("rating"):
            return -1.0
        return scoring_service.quality_score(float(x["rating"]), int(x.get("reviews") or 0))

    rated = sorted((x for x in usable if x.get("rating") and int(x.get("reviews") or 0) >= 3),
                   key=rank, reverse=True)
    rest = [x for x in usable if x not in rated]
    return (rated + rest)[:limit]


async def discover(
    query: str, country_iso: str, language: str, allowed_domains: set[str],
    budget_max: Optional[float], budget_currency: Optional[str],
    lookups: int | None = None,
) -> Optional[list[dict]]:
    """1 SerpApi search + up to `lookups` product lookups.

    Returns items ready for catalog_service.save_discovery (each product with the
    direct links of shops in `allowed_domains`), or None when SerpApi can't be used
    (no key, quota used up, request failed): the caller then falls back to the scraper."""
    lookups = lookups or settings.catalog_lookups_per_query
    results = await asyncio.to_thread(serpapi_service.search, query, country_iso, language)
    if results is None:
        return None
    chosen = pick_products(results, budget_max, budget_currency, country_iso, lookups)
    items: list[dict] = []
    for x in chosen:
        stores = await asyncio.to_thread(serpapi_service.product_stores, x["immersive_product_page_token"])
        if stores is None:        # quota ran out mid-way: keep what we have
            break
        offers, seen = [], set()
        for s in stores:
            link = s.get("link")
            if not _has_direct_link(link) or link in seen:
                continue
            dom = match_domain(link, allowed_domains)
            if not dom:
                continue
            seen.add(link)
            offers.append({
                "url": link, "domain": dom, "shop_name": s.get("name"),
                "price": s.get("extracted_price"),
                "currency": currency_from_price(s.get("price"), country_iso),
                "rating": s.get("rating") or x.get("rating"),
                "review_count": s.get("reviews") or x.get("reviews"),
            })
        if offers:
            items.append({
                "product": {
                    "google_product_id": str(x.get("product_id") or x.get("immersive_product_page_token")[:40]),
                    "title": x["title"], "image_url": x.get("thumbnail"),
                    "category": query,
                },
                "offers": offers,
            })
    logger.info("[CATALOG] discovered %d product(s) with shop links for %r", len(items), query)
    return items


async def refresh_items(items: list[dict], use_cache: bool = False) -> dict:
    """Download the shop pages of these catalog items (for a user waiting on a search)
    and store the facts found. use_cache=False always downloads the live page."""
    offers = [it["offer"] for it in items]
    if not offers:
        return {"updated": 0, "failed": 0, "price_changes": 0}
    pages = await scraper_service.scrape_urls(
        [o["url"] for o in offers],
        priority=scraper_service.Priority.P1_USER_REQUEST,
        use_cache=use_cache,
    )
    return await asyncio.to_thread(catalog_service.apply_pages, offers, pages)


async def verify_items(items: list[dict]) -> dict:
    """First check of freshly discovered offers (may use the 24 h page cache)."""
    return await refresh_items(items, use_cache=True)


async def refresh_due_once(limit: int | None = None, after_hours: int | None = None) -> dict:
    """Background job: re-check the oldest offers and record price/stock changes."""
    limit = limit or settings.catalog_refresh_batch
    after_hours = after_hours or settings.catalog_refresh_after_hours
    offers = await asyncio.to_thread(catalog_service.due_offers, limit, after_hours)
    if not offers:
        return {"checked": 0}
    pages = await scraper_service.scrape_urls(
        [o["url"] for o in offers],
        priority=scraper_service.Priority.P5_BACKGROUND, use_cache=False,
    )
    stats = await asyncio.to_thread(catalog_service.apply_pages, offers, pages)
    stats["checked"] = len(offers)
    logger.info("[CATALOG-REFRESH] %s", stats)
    return stats


async def refresh_loop() -> None:
    """Runs forever (started from the app's lifespan). Never raises."""
    interval = max(1, settings.catalog_refresh_interval_minutes) * 60
    await asyncio.sleep(60)    # let the server finish starting
    while True:
        try:
            await refresh_due_once()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("[CATALOG-REFRESH] run failed: %s", exc)
        await asyncio.sleep(interval)
