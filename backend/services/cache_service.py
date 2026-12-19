import logging
from typing import Optional

from services.supabase_service import get_supabase_admin

logger = logging.getLogger(__name__)

_SIMILARITY_THRESHOLD = 0.92


def _country_key(country: str | None) -> str:
    """Normalise the user's country so 'Romania' and 'romania ' share cache entries."""
    return (country or "").strip().lower()


def lookup_cache(
    embedding: list[float],
    category: str,
    budget_max: Optional[float] = None,
    budget_currency: Optional[str] = None,
    country: str = "",
) -> Optional[list[dict]]:
    """
    Query the semantic cache using pgvector cosine similarity + metadata filters.
    A hit needs the same country, same category, a compatible budget and a similar
    meaning (cosine similarity above the threshold).
    Returns the cached products list on a hit, or None on a miss.
    Runs synchronously — call via run_in_threadpool from async handlers.
    """
    supabase = get_supabase_admin()
    vec_str = "[" + ",".join(str(v) for v in embedding) + "]"
    try:
        result = supabase.rpc(
            "find_similar_search",
            {
                "query_vec": vec_str,
                "p_category": category,
                "p_budget_max": budget_max,
                "p_budget_currency": budget_currency,
                "p_threshold": _SIMILARITY_THRESHOLD,
                "p_country": _country_key(country),
            },
        ).execute()
        if result.data:
            return result.data[0]["results_json"]
    except Exception as exc:
        # Most likely cause: migration 012 (search_cache.country) isn't applied yet.
        # Failing closed (no cache) is safe; serving another country's results is not.
        logger.warning("Cache lookup error (is migration 012 applied?): %s", exc)
    return None


def save_cache(
    query_text: str,
    embedding: list[float],
    category: str,
    budget_max: Optional[float],
    budget_currency: Optional[str],
    preference: Optional[str],
    results_json: list[dict],
    country: str = "",
) -> None:
    """
    Persist a fresh search result to the semantic cache (6-hour TTL set by DB default).
    Runs synchronously — safe to call from a FastAPI BackgroundTask.
    """
    supabase = get_supabase_admin()
    vec_str = "[" + ",".join(str(v) for v in embedding) + "]"
    try:
        supabase.table("search_cache").insert(
            {
                "query_text": query_text,
                "query_embedding": vec_str,
                "category": category,
                "budget_max": budget_max,
                "budget_currency": budget_currency or "USD",
                "preference": preference,
                "results_json": results_json,
                "country": _country_key(country),
            }
        ).execute()
    except Exception as exc:
        logger.warning("Cache save error (is migration 012 applied?): %s", exc)


def clear_all_caches() -> dict:
    """
    Wipe every cache that holds search or page data:
      1. Supabase search_cache  — finished product results
      2. Supabase scrape_cache  — downloaded product pages
      3. shop_policy_cache      — per-shop shipping/return policy info (memory)
    Returns a summary dict.
    """
    from services import shop_policy_cache

    summary: dict = {}
    supabase = get_supabase_admin()

    # Supabase requires a filter on delete; a never-null column filter matches every row.
    for table, key in (("search_cache", "id"), ("scrape_cache", "url")):
        try:
            supabase.table(table).delete().not_.is_(key, "null").execute()
            summary[f"supabase_{table}"] = "cleared"
            logger.info("[CACHE] Supabase %s wiped", table)
        except Exception as exc:
            summary[f"supabase_{table}"] = f"error: {exc}"
            logger.error("[CACHE] Supabase %s clear failed: %s", table, exc)

    summary.update(shop_policy_cache.clear())
    logger.info("[CACHE] all caches cleared: %s", summary)
    return summary
