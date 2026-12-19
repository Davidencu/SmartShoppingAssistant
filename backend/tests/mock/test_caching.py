"""
The simplified caching architecture:

  1. search_cache      — finished results, matched by meaning AND country (Supabase)
  2. scrape_cache      — downloaded pages, one batch lookup per search (Supabase)
  3. shop_policy_cache — per-shop shipping/return info, 24 h (memory)
"""
import asyncio
from unittest.mock import MagicMock, patch

import services.scraper_service as svc
from services import cache_service, shop_policy_cache


# ── shop_policy_cache ─────────────────────────────────────────────────────────

class TestShopPolicyCache:
    def setup_method(self):
        shop_policy_cache.clear()

    def test_reserve_is_granted_once_per_shop(self):
        assert shop_policy_cache.reserve("emag.ro") is True
        assert shop_policy_cache.reserve("emag.ro") is False
        assert shop_policy_cache.reserve("altex.ro") is True

    def test_unknown_shop_returns_empty_policy(self):
        assert shop_policy_cache.get("never-seen.ro") == {"shipping_url": None, "return_text": None}

    def test_put_policy_then_get(self):
        shop_policy_cache.reserve("emag.ro")
        shop_policy_cache.put_policy("emag.ro", "https://emag.ro/livrare", "Retur 30 zile")
        assert shop_policy_cache.get("emag.ro") == {
            "shipping_url": "https://emag.ro/livrare", "return_text": "Retur 30 zile",
        }

    def test_entries_expire_after_24h(self, mocker):
        now = [1000.0]
        mocker.patch.object(shop_policy_cache.time, "monotonic", side_effect=lambda: now[0])
        shop_policy_cache.reserve("emag.ro")
        shop_policy_cache.put_policy("emag.ro", "https://emag.ro/livrare", None)

        now[0] += shop_policy_cache.TTL_SECONDS - 1
        assert shop_policy_cache.get("emag.ro")["shipping_url"] == "https://emag.ro/livrare"

        now[0] += 2  # just past 24 h
        assert shop_policy_cache.get("emag.ro")["shipping_url"] is None
        # A failed or stale lookup is retried: the shop can be claimed again.
        assert shop_policy_cache.reserve("emag.ro") is True

    def test_store_stays_bounded(self, mocker):
        mocker.patch.object(shop_policy_cache, "MAX_SHOPS", 3)
        for i in range(10):
            shop_policy_cache.reserve(f"shop{i}.ro")
        assert len(shop_policy_cache._entries) == 3

    def test_clear_reports_count(self):
        shop_policy_cache.reserve("a.ro")
        shop_policy_cache.reserve("b.ro")
        assert shop_policy_cache.clear() == {"shop_policy_entries_cleared": 2}
        assert shop_policy_cache.get("a.ro")["shipping_url"] is None


# ── scrape_urls: one batch lookup, only misses are downloaded ────────────────

URL_HIT = "https://shop-a.ro/frigider-arctic-123456"
URL_MISS = "https://shop-b.ro/frigider-samsung-654321"


def _page(url: str, text: str = "content") -> dict:
    return {"url": url, "markdown": text, "jsonld": {}}


class TestScrapeUrlsCaching:
    def test_hit_is_served_from_cache_and_only_miss_is_downloaded(self):
        submitted: list[str] = []

        async def _go():
            async def _submit(url, priority):
                submitted.append(url)
                fut = asyncio.get_running_loop().create_future()
                fut.set_result(_page(url, "fresh"))
                return fut

            with patch.object(svc, "_db_cache_get_many", return_value={URL_HIT: _page(URL_HIT, "cached")}) as many, \
                 patch.object(svc._scheduler, "submit", side_effect=_submit):
                results = await svc.scrape_urls([URL_HIT, URL_MISS])
                return results, many

        results, many = asyncio.run(_go())

        assert submitted == [URL_MISS]                       # the hit never touches the network
        assert many.call_count == 1                          # one batch query, not one per URL
        by_url = {r["url"]: r["markdown"] for r in results}
        assert by_url == {URL_HIT: "cached", URL_MISS: "fresh"}

    def test_cache_error_degrades_to_live_download(self):
        """If Supabase is down every URL is simply downloaded."""
        submitted: list[str] = []

        async def _go():
            async def _submit(url, priority):
                submitted.append(url)
                fut = asyncio.get_running_loop().create_future()
                fut.set_result(_page(url))
                return fut

            with patch("services.supabase_service.get_supabase_admin", side_effect=RuntimeError("db down")), \
                 patch.object(svc._scheduler, "submit", side_effect=_submit):
                return await svc.scrape_urls([URL_HIT, URL_MISS])

        asyncio.run(_go())
        assert sorted(submitted) == sorted([URL_HIT, URL_MISS])

    def test_progress_callback_fires_for_cached_urls_too(self):
        events: list[tuple[int, int]] = []

        async def _go():
            async def _on_done(url, done, total):
                events.append((done, total))

            with patch.object(svc, "_db_cache_get_many", return_value={URL_HIT: _page(URL_HIT)}):
                await svc.scrape_urls([URL_HIT], on_done=_on_done)

        asyncio.run(_go())
        assert events == [(1, 1)]

    def test_batch_query_filters_by_age_and_content(self):
        rows = [
            {"url": URL_HIT, "markdown": "ok", "jsonld": {}},
            {"url": URL_MISS, "markdown": "", "jsonld": {}},   # empty page is not a hit
        ]
        client = MagicMock()
        query = client.table.return_value.select.return_value.in_.return_value.gte.return_value
        query.execute.return_value.data = rows
        with patch("services.supabase_service.get_supabase_admin", return_value=client):
            hits = svc._db_cache_get_many([URL_HIT, URL_MISS])

        assert list(hits) == [URL_HIT]
        client.table.assert_called_once_with("scrape_cache")
        assert client.table.return_value.select.return_value.in_.return_value.gte.call_args.args[0] == "scraped_at"

    def test_fetch_one_sync_no_longer_queries_the_cache(self):
        """The cache is checked once in scrape_urls — not again per URL."""
        with patch.object(svc, "_fetch_direct_sync", return_value={"url": URL_MISS, "markdown": "x"}), \
             patch.object(svc, "_db_cache_put_bg") as put, \
             patch("services.supabase_service.get_supabase_admin") as db:
            svc._fetch_one_sync(URL_MISS)

        db.assert_not_called()
        put.assert_called_once()

    def test_removed_structures_are_gone(self):
        for name in ("BloomFilter", "_LRUCache", "_url_cache", "_scraped_bloom", "_policy_cache",
                     "clear_memory_cache", "_db_cache_get", "_db_cache_get_batch"):
            assert not hasattr(svc, name), f"{name} should have been removed"

    def test_parsers_are_not_memoised(self):
        from services.jsonld_service import extract_bs4_facts, extract_jsonld_facts
        assert not hasattr(extract_jsonld_facts, "cache_info")
        assert not hasattr(extract_bs4_facts, "cache_info")


# ── search_cache: country is part of the cache key ───────────────────────────

class TestSearchCacheCountry:
    def test_lookup_sends_normalised_country(self, mocker):
        client = MagicMock()
        client.rpc.return_value.execute.return_value.data = [{"results_json": [{"title": "x"}]}]
        mocker.patch.object(cache_service, "get_supabase_admin", return_value=client)

        out = cache_service.lookup_cache([0.1] * 4, "Fridge", 2500.0, "RON", " Romania ")

        assert out == [{"title": "x"}]
        name, params = client.rpc.call_args.args
        assert name == "find_similar_search"
        assert params["p_country"] == "romania"

    def test_save_stores_normalised_country(self, mocker):
        client = MagicMock()
        mocker.patch.object(cache_service, "get_supabase_admin", return_value=client)

        cache_service.save_cache("q", [0.1] * 4, "Fridge", 2500.0, "RON", None, [], "Romania")

        row = client.table.return_value.insert.call_args.args[0]
        assert row["country"] == "romania"

    def test_unknown_country_is_empty_string(self, mocker):
        client = MagicMock()
        client.rpc.return_value.execute.return_value.data = []
        mocker.patch.object(cache_service, "get_supabase_admin", return_value=client)
        cache_service.lookup_cache([0.1], "Fridge")
        assert client.rpc.call_args.args[1]["p_country"] == ""

    def test_lookup_fails_closed_when_migration_missing(self, mocker):
        client = MagicMock()
        client.rpc.return_value.execute.side_effect = Exception("function find_similar_search does not exist")
        mocker.patch.object(cache_service, "get_supabase_admin", return_value=client)
        assert cache_service.lookup_cache([0.1], "Fridge", country="Romania") is None

    def test_migration_adds_country_and_drops_old_function(self):
        import pathlib
        sql = (pathlib.Path(__file__).parents[3] / "supabase/migrations/012_search_cache_country.sql").read_text()
        assert "ADD COLUMN IF NOT EXISTS country" in sql
        assert "DROP FUNCTION IF EXISTS public.find_similar_search" in sql
        assert "sc.country = LOWER(p_country)" in sql


class TestTranslation:
    """_t() receives language NAMES from the pipeline; it used to fall back to English for all of them."""

    def test_language_name_is_translated(self):
        from routers.search import _t
        assert _t("Romanian", "results_header").startswith("Iată")
        assert _t("German", "results_header").startswith("Hier sind")

    def test_iso_code_still_works(self):
        from routers.search import _t
        assert _t("ro", "results_header").startswith("Iată")

    def test_unknown_language_falls_back_to_english(self):
        from routers.search import _t
        assert _t("Klingon", "results_header") == "Here are the top products ranked by value score:"

    def test_every_supported_language_has_a_header(self):
        from routers.search import _ISO_TO_LANGUAGE, _STATUS_I18N, _t
        for code in _STATUS_I18N:
            assert _t(_ISO_TO_LANGUAGE[code], "results_header") == _STATUS_I18N[code]["results_header"]


class TestPipelinePassesCountry:
    """The chat endpoint must hand the user's country to both cache calls."""

    def test_country_reaches_lookup_and_save(self, client, mock_supabase, auth_token, mocker):
        from tests.conftest import sse_result

        profile = MagicMock()
        profile.data = {"city": "Cluj-Napoca", "country": "Romania"}
        (mock_supabase.table.return_value.select.return_value
         .eq.return_value.single.return_value.execute.return_value) = profile

        intent = {
            "intent": "SEARCH", "reply": None,
            "collected_params": {"category": "Fridge", "budget": "2500 RON", "budget_max": 2500.0,
                                 "budget_currency": "RON", "preference": "no frost"},
            "localized_search_query": "frigider", "local_domains": ["emag.ro"],
            "language_code": "ro",
        }
        mocker.patch("services.gemini_service.classify_intent", return_value=intent)
        mocker.patch("services.gemini_service.generate_embedding", return_value=[0.1] * 768)
        lookup = mocker.patch("services.cache_service.lookup_cache", return_value=[{
            "rank": 1, "title": "Frigider Arctic", "url": "https://emag.ro/frigider-arctic-123456",
            "price": 1999.0, "currency": "RON", "image_url": None,
            "scores": {"cost_efficiency": 80, "quality_confidence": 80, "logistics": 80, "trust": 80},
            "value_score": 80.0, "reasoning": "ok",
        }])

        resp = client.post(
            "/search/chat",
            json={"messages": [{"role": "user", "content": "frigider sub 2500 lei"}]},
            headers={"Authorization": f"Bearer {auth_token}"},
        )
        data = sse_result(resp)

        assert lookup.call_args.args[-1] == "Romania"
        assert data["from_cache"] is True
        # Cache hits used to come back without a reply, so the UI showed its English default.
        assert data["reply"].startswith("Iată")


# ── clear_all_caches ─────────────────────────────────────────────────────────

class TestClearAllCaches:
    def test_wipes_both_supabase_tables_and_memory(self, mocker):
        client = MagicMock()
        mocker.patch.object(cache_service, "get_supabase_admin", return_value=client)
        shop_policy_cache.clear()
        shop_policy_cache.reserve("emag.ro")

        summary = cache_service.clear_all_caches()

        tables = [c.args[0] for c in client.table.call_args_list]
        assert tables == ["search_cache", "scrape_cache"]
        assert summary["supabase_search_cache"] == "cleared"
        assert summary["supabase_scrape_cache"] == "cleared"
        assert summary["shop_policy_entries_cleared"] == 1

    def test_one_failing_table_does_not_stop_the_rest(self, mocker):
        client = MagicMock()
        client.table.side_effect = [Exception("boom"), MagicMock()]
        mocker.patch.object(cache_service, "get_supabase_admin", return_value=client)

        summary = cache_service.clear_all_caches()

        assert summary["supabase_search_cache"].startswith("error")
        assert summary["supabase_scrape_cache"] == "cleared"
