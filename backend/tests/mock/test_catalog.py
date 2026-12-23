"""Catalog-first data flow with every outside service faked (no network, no database)."""
import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from core.config import settings
from models.search import IntentParams
from routers import search as S
from services import catalog_pipeline as cp
from services import catalog_service as cs
from services import serpapi_service
from services.jsonld_service import extract_jsonld_facts

PARAMS = IntentParams(category="headphones", budget_max=800.0, budget_currency="RON")


def _run(coro):
    return asyncio.run(coro)


# ── query keys ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("a,b", [
    ("Căști ANC sub 800 lei", "casti anc"),
    ("casti anc buy", "casti anc"),
    ("Frigider cu congelator pana in 2500 ron", "frigider cu congelator"),
    ("laptop gaming up to 4000 RON", "laptop gaming"),
])
def test_normalize_query_ignores_budget_diacritics_and_filler(a, b):
    assert cs.normalize_query(a) == cs.normalize_query(b) == b


def test_normalize_query_keeps_model_numbers():
    assert cs.normalize_query("Sony WH-1000XM5 sub 1500 lei") == "sony wh 1000xm5"


# ── currency / domain helpers ────────────────────────────────────────────────

@pytest.mark.parametrize("text,country,expected", [
    ("1.299,00 RON", "ro", "RON"), ("2.499 lei", "ro", "RON"), ("€12.50", "ro", "EUR"),
    ("$19.99", "ro", "USD"), ("1299", "ro", "RON"), (None, "de", "EUR"),
])
def test_currency_from_price(text, country, expected):
    assert cp.currency_from_price(text, country) == expected


def test_match_domain_handles_www_and_subdomains():
    allowed = {"emag.ro", "altex.ro"}
    assert cp.match_domain("https://www.emag.ro/x/pd/1", allowed) == "emag.ro"
    assert cp.match_domain("https://m.altex.ro/x", allowed) == "altex.ro"
    assert cp.match_domain("https://evilemag.ro/x", allowed) is None


# ── choosing which products get a (paid) lookup ──────────────────────────────

def _g(title, price, rating=None, reviews=0, token="t"):
    return {"title": title, "extracted_price": price, "price": f"{price} RON", "rating": rating,
            "reviews": reviews, "immersive_product_page_token": token + title}


def test_pick_products_prefers_well_reviewed_and_respects_limit():
    results = [_g("a", 500), _g("b", 520, 4.8, 900), _g("c", 510, 4.5, 20), _g("d", 530, 5.0, 1)]
    picked = cp.pick_products(results, None, None, "ro", 2)
    assert [x["title"] for x in picked] == ["b", "c"]


def test_pick_products_drops_price_outliers_and_over_budget():
    results = [_g("ok", 400, 4.5, 50), _g("outlier", 400000, 4.9, 999), _g("pricey", 1500, 4.9, 500)]
    picked = cp.pick_products(results, 800.0, "RON", "ro", 3)
    assert [x["title"] for x in picked] == ["ok"]


def test_pick_products_skips_results_that_cannot_be_looked_up():
    results = [{"title": "no token", "extracted_price": 100}, _g("fine", 100)]
    assert [x["title"] for x in cp.pick_products(results, None, None, "ro", 3)] == ["fine"]


# ── discovery with a fake SerpApi ────────────────────────────────────────────

def _fake_serpapi(monkeypatch, results, stores_by_token):
    calls = {"search": 0, "stores": 0}

    def search(*a, **k):
        calls["search"] += 1
        return results

    def stores(token):
        calls["stores"] += 1
        return stores_by_token.get(token, [])

    monkeypatch.setattr(serpapi_service, "search", search)
    monkeypatch.setattr(serpapi_service, "product_stores", stores)
    return calls


def test_discover_keeps_only_direct_links_to_supported_shops(monkeypatch):
    results = [_g("Sony", 700, 4.8, 500)]
    stores = {"tSony": [
        {"name": "eMAG", "link": "https://www.emag.ro/sony/pd/X1", "extracted_price": 690, "price": "690 RON"},
        {"name": "Google", "link": "https://www.google.com/shopping/x", "extracted_price": 1},
        {"name": "Foreign", "link": "https://shop.example.de/p/1", "extracted_price": 5},
    ]}
    calls = _fake_serpapi(monkeypatch, results, stores)
    items = _run(cp.discover("casti", "ro", "ro", {"emag.ro"}, None, None, lookups=2))
    assert calls == {"search": 1, "stores": 1}
    assert len(items) == 1 and [o["url"] for o in items[0]["offers"]] == ["https://www.emag.ro/sony/pd/X1"]
    assert items[0]["offers"][0]["currency"] == "RON"


def test_discover_returns_none_when_serpapi_unavailable(monkeypatch):
    monkeypatch.setattr(serpapi_service, "search", lambda *a, **k: None)
    assert _run(cp.discover("casti", "ro", "ro", {"emag.ro"}, None, None)) is None


def test_discover_skips_products_without_any_supported_shop(monkeypatch):
    _fake_serpapi(monkeypatch, [_g("X", 100, 4, 10)], {"tX": [{"link": "https://nope.example/p", "name": "n"}]})
    assert _run(cp.discover("q", "ro", "ro", {"emag.ro"}, None, None)) == []


# ── SerpApi quota guard ──────────────────────────────────────────────────────

def test_quota_guard_blocks_calls_past_the_limit(monkeypatch):
    monkeypatch.setattr(settings, "serpapi_api_key", "k")
    monkeypatch.setattr(settings, "serpapi_monthly_limit", 10)
    monkeypatch.setattr(serpapi_service, "usage_this_month", lambda: 10)
    monkeypatch.setattr(serpapi_service, "_get", lambda p: pytest.fail("must not call SerpApi"))
    assert serpapi_service.search("q") is None
    assert serpapi_service.product_stores("tok") is None


def test_quota_guard_fails_closed_when_counter_unreadable(monkeypatch):
    monkeypatch.setattr(settings, "serpapi_api_key", "k")
    monkeypatch.setattr(serpapi_service, "usage_this_month", lambda: None)
    assert serpapi_service.quota_left() is False


def test_serpapi_without_key_is_off(monkeypatch):
    monkeypatch.setattr(settings, "serpapi_api_key", "")
    assert serpapi_service.search("q") is None


# ── catalog rows ─────────────────────────────────────────────────────────────

def _item(verified=True, price=100, checked_hours_ago=1, facts=None, availability="In Stock"):
    return {
        "offer": {
            "id": "o1", "product_id": "p1", "url": "https://emag.ro/x/pd/1", "price": price,
            "currency": "RON", "availability": availability, "verified": verified,
            "rating": 4.5, "review_count": 120, "facts": facts or {},
            "last_checked": (datetime.now(timezone.utc) - timedelta(hours=checked_hours_ago)).isoformat(),
        },
        "product": {"id": "p1", "title": "Sony WH-CH720N", "image_url": "https://img/x.jpg"},
    }


def test_stale_items_flags_old_and_unverified_offers():
    fresh, old, unverified = _item(checked_hours_ago=1), _item(checked_hours_ago=30), _item(verified=False)
    assert cs.stale_items([fresh, old, unverified], 6) == [old, unverified]


def test_verified_offer_record_uses_page_facts_and_fills_rating_from_google():
    rec = cs.item_to_record(_item(facts={"name": "Sony WH-CH720N Black", "_has_buy_button": True}))
    assert rec["_unverified"] is False and rec["has_buy_button"] is True
    assert rec["jsonld"]["name"] == "Sony WH-CH720N Black"
    assert rec["jsonld"]["rating"] == "4.5/5 (120 reviews)"      # page had none
    assert rec["jsonld"]["page_type"] == "product" and "_has_buy_button" not in rec["jsonld"]


def test_unverified_offer_record_is_marked_and_treated_as_for_sale():
    rec = cs.item_to_record(_item(verified=False, availability=None))
    assert rec["_unverified"] is True and rec["has_buy_button"] is True
    assert rec["jsonld"]["price"] == 100.0 and rec["jsonld"]["image"] == "https://img/x.jpg"


def test_parse_rating():
    assert cs.parse_rating("4.6/5 (312 reviews)") == (4.6, 312)
    assert cs.parse_rating("nothing") == (None, 0)


def _sb(monkeypatch):
    sb = MagicMock()
    monkeypatch.setattr(cs, "get_supabase_admin", lambda: sb)
    return sb


def _page(url, price=95, availability="In Stock"):
    return {"url": url, "markdown": "x" * 300, "has_buy_button": True,
            "jsonld": {"price": price, "currency": "RON", "availability": availability, "gtin": "5901234123457"}}


def test_apply_pages_writes_history_when_price_changes(monkeypatch):
    sb = _sb(monkeypatch)
    offer = _item()["offer"]
    stats = cs.apply_pages([offer], [_page(offer["url"], price=95)])
    assert stats["updated"] == 1 and stats["failed"] == 0
    inserted = [c for c in sb.table.call_args_list if c.args == ("catalog_price_history",)]
    assert inserted, "a price-history row is expected when the price changed (100 → 95)"


def test_apply_pages_no_history_row_when_nothing_changed(monkeypatch):
    sb = _sb(monkeypatch)
    offer = _item(price=95)["offer"]
    offer["availability"] = "In Stock"
    cs.apply_pages([offer], [_page(offer["url"], price=95)])
    assert not [c for c in sb.table.call_args_list if c.args == ("catalog_price_history",)]


def test_apply_pages_counts_failures_and_switches_offer_off_after_three(monkeypatch):
    sb = _sb(monkeypatch)
    offer = _item()["offer"]
    offer["fail_count"] = 2
    stats = cs.apply_pages([offer], [{"url": offer["url"], "markdown": "", "_blocked": True, "jsonld": {}}])
    assert stats["failed"] == 1
    update_payload = sb.table.return_value.update.call_args.args[0]
    assert update_payload["fail_count"] == 3 and update_payload["active"] is False


def test_jsonld_extracts_gtin_and_mpn():
    html = ('<script type="application/ld+json">{"@type":"Product","name":"X","gtin13":"5901234123457",'
            '"mpn":" AB-12 ","offers":{"price":"10"}}</script>')
    facts = extract_jsonld_facts(html)
    assert facts["gtin"] == "5901234123457" and facts["mpn"] == "AB-12"


def test_jsonld_ignores_malformed_gtin():
    html = '<script type="application/ld+json">{"@type":"Product","name":"X","gtin":"12","offers":{"price":"1"}}</script>'
    assert "gtin" not in extract_jsonld_facts(html)


# ── routing: when is the catalog used? ───────────────────────────────────────

def test_catalog_enabled_rules(monkeypatch):
    monkeypatch.setattr(settings, "serpapi_api_key", "k")
    monkeypatch.setattr(settings, "data_source", "auto")
    assert S._catalog_enabled("ro", False) is True
    assert S._catalog_enabled("", False) is False          # unknown country
    assert S._catalog_enabled("ro", True) is False         # worldwide search
    monkeypatch.setattr(settings, "data_source", "scraper")
    assert S._catalog_enabled("ro", False) is False
    monkeypatch.setattr(settings, "data_source", "auto")
    monkeypatch.setattr(settings, "serpapi_api_key", "")
    assert S._catalog_enabled("ro", False) is False        # no key


# ── the whole flow, with fakes ───────────────────────────────────────────────

@pytest.fixture
def flow(monkeypatch):
    log = {"discover": 0, "refresh": [], "saved": 0, "ranked": [], "touched": 0}
    state = {"known": None, "items": [_item()], "found": [{"product": {"title": "t"}, "offers": [{}]}]}

    async def fake_to_thread_pool(fn, *a, **k):
        return fn(*a, **k)

    monkeypatch.setattr(S, "run_in_threadpool", fake_to_thread_pool)
    monkeypatch.setattr(cs, "find_query", lambda *a, **k: state["known"])
    monkeypatch.setattr(cs, "get_catalog_items", lambda ids: state["items"])
    monkeypatch.setattr(cs, "touch_query", lambda qid: log.__setitem__("touched", log["touched"] + 1))
    monkeypatch.setattr(cs, "mark_shown", lambda ids: None)

    def save(*a, **k):
        log["saved"] += 1
        return ["p1"]
    monkeypatch.setattr(cs, "save_discovery", save)

    async def discover(*a, **k):
        log["discover"] += 1
        return state["found"]

    async def refresh(items, use_cache=False):
        log["refresh"].append((len(items), use_cache))
        return {}

    monkeypatch.setattr(cp, "discover", discover)
    monkeypatch.setattr(cp, "refresh_items", refresh)
    monkeypatch.setattr(cp, "verify_items", lambda items: refresh(items, True))

    async def fake_rank(records, params, city, country, **kw):
        log["ranked"].append(records)
        return [{"url": r["url"], "reasoning": "ok", "rank": 1} for r in records]

    monkeypatch.setattr(S, "_rank_pages", fake_rank)
    monkeypatch.setattr(S.retailers_service, "get_domains_for_country", lambda *a, **k: ["emag.ro"])
    monkeypatch.setattr(S.retailers_service, "get_global_domains", lambda *a, **k: [])
    return log, state


def _flow(**kw):
    return _run(S._run_catalog_flow(
        "casti anc sub 800 lei", PARAMS, "Bucuresti", "Romania", "ro", None, kw.get("excluded"),
    ))


def test_known_query_uses_catalog_without_serpapi(flow):
    log, state = flow
    state["known"] = {"id": "q1", "product_ids": ["p1"]}
    result = _flow()
    assert result and log["discover"] == 0 and log["saved"] == 0 and log["touched"] == 1


def test_known_query_rechecks_only_stale_offers_live(flow):
    log, state = flow
    state["known"] = {"id": "q1", "product_ids": ["p1"]}
    state["items"] = [_item(checked_hours_ago=1), _item(checked_hours_ago=48)]
    _flow()
    assert log["refresh"] == [(1, False)]     # one stale offer, live download (no page cache)


def test_new_query_runs_discovery_saves_and_verifies(flow):
    log, state = flow
    result = _flow()
    assert result and log["discover"] == 1 and log["saved"] == 1
    assert log["refresh"] == [(1, True)]


def test_known_query_with_nothing_valid_falls_through_to_discovery(flow, monkeypatch):
    log, state = flow
    state["known"] = {"id": "q1", "product_ids": ["p1"]}
    calls = {"n": 0}

    async def rank(records, *a, **k):
        calls["n"] += 1
        return [] if calls["n"] == 1 else [{"url": records[0]["url"], "reasoning": "", "rank": 1}]

    monkeypatch.setattr(S, "_rank_pages", rank)
    assert _flow() and log["discover"] == 1


def test_serpapi_unavailable_returns_empty_so_scraper_pipeline_takes_over(flow, monkeypatch):
    log, state = flow

    async def none(*a, **k):
        return None

    monkeypatch.setattr(cp, "discover", none)
    assert _flow() == []


def test_excluded_urls_are_not_shown_again(flow):
    log, state = flow
    state["known"] = {"id": "q1", "product_ids": ["p1"]}
    assert _flow(excluded={"https://emag.ro/x/pd/1"}) == []


def test_unverified_price_is_flagged_in_the_answer(flow):
    log, state = flow
    state["known"] = {"id": "q1", "product_ids": ["p1"]}
    state["items"] = [_item(verified=False)]
    result = _flow()
    assert "Google" in result[0]["reasoning"]
