"""
SerpApi client (Google Shopping) used to DISCOVER products for a new query.

Cost control: every call is counted in Supabase (api_usage, per month). Once the
monthly limit is reached, `search` and `product_stores` return None, and the
caller falls back to the scraper pipeline.

  search()          one Google Shopping search           → list of products
  product_stores()  one Immersive Product lookup         → direct shop links + prices
"""
import logging
from datetime import datetime, timezone
from typing import Optional

from curl_cffi.requests import Session

from core.config import settings

logger = logging.getLogger(__name__)

_ENDPOINT = "https://serpapi.com/search.json"
_TIMEOUT = 60


def is_configured() -> bool:
    return bool(settings.serpapi_api_key)


def _month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def usage_this_month() -> Optional[int]:
    """Searches counted this month, or None when the counter can't be read."""
    try:
        from services.supabase_service import get_supabase_admin
        res = (
            get_supabase_admin().table("api_usage").select("serpapi")
            .eq("month", _month()).execute()
        )
        return int(res.data[0]["serpapi"]) if res.data else 0
    except Exception as exc:
        logger.warning("[SERPAPI] usage counter unreadable: %s", exc)
        return None


def _count_call() -> None:
    try:
        from services.supabase_service import get_supabase_admin
        get_supabase_admin().rpc(
            "increment_serpapi_usage", {"p_month": _month(), "p_n": 1}
        ).execute()
    except Exception as exc:
        logger.warning("[SERPAPI] could not record usage: %s", exc)


def quota_left(needed: int = 1) -> bool:
    """True when `needed` more calls fit under the monthly limit.

    Fails closed: if the counter can't be read, no calls are made, so a broken
    database can never cause unbounded spending."""
    used = usage_this_month()
    if used is None:
        return False
    return used + needed <= settings.serpapi_monthly_limit


def _get(params: dict) -> Optional[dict]:
    try:
        with Session() as s:
            resp = s.get(_ENDPOINT, params={**params, "api_key": settings.serpapi_api_key},
                         timeout=_TIMEOUT)
        _count_call()
        data = resp.json()
    except Exception as exc:
        logger.warning("[SERPAPI] request failed: %s", exc)
        return None
    if data.get("error"):
        logger.warning("[SERPAPI] API error: %s", data["error"])
        return None
    return data


def search(query: str, country_code: str = "ro", language: str = "ro") -> Optional[list[dict]]:
    """One Google Shopping search. Returns the shopping results, or None when the
    quota is used up, the key is missing or the call failed."""
    if not is_configured() or not quota_left(1):
        return None
    data = _get({
        "engine": "google_shopping", "q": query,
        "gl": country_code.lower(), "hl": language.lower(),
        "google_domain": f"google.{country_code.lower()}",
    })
    if data is None:
        return None
    results = data.get("shopping_results") or []
    logger.info("[SERPAPI] search %r (%s) → %d results", query, country_code, len(results))
    return results


def product_stores(page_token: str) -> Optional[list[dict]]:
    """One Immersive Product lookup: the shops that sell a product, each with the
    shop's own product-page link. None when quota/key/call fails."""
    if not page_token or not is_configured() or not quota_left(1):
        return None
    data = _get({"engine": "google_immersive_product", "page_token": page_token})
    if data is None:
        return None
    return (data.get("product_results") or {}).get("stores") or []
