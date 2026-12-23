"""Specialty + mainstream shops are searched in parallel and ranked together (no network)."""
import asyncio

import pytest

from models.search import IntentParams
from routers import search as S

PARAMS = IntentParams(category="headphones", budget_max=800.0, budget_currency="RON")


def _page(url):
    return {"url": url, "markdown": "x" * 300, "jsonld": {"price": 100}}


def _prod(url, score):
    return {"url": url, "value_score": score, "title": url}


# ── specialty slot ───────────────────────────────────────────────────────────

NICHE = {"evomag.ro"}


def test_slot_kept_when_niche_product_is_close():
    approved = [_prod("https://emag.ro/a", 90), _prod("https://emag.ro/b", 85),
                _prod("https://emag.ro/c", 80), _prod("https://www.evomag.ro/d", 75)]
    shown = S._reserve_specialty_slot(approved, NICHE)
    assert [p["url"] for p in shown] == ["https://emag.ro/a", "https://emag.ro/b", "https://www.evomag.ro/d"]


def test_slot_not_used_when_niche_product_is_much_worse():
    approved = [_prod("https://emag.ro/a", 90), _prod("https://emag.ro/b", 85),
                _prod("https://emag.ro/c", 80), _prod("https://evomag.ro/d", 50)]
    assert [p["url"] for p in S._reserve_specialty_slot(approved, NICHE)][-1] == "https://emag.ro/c"


def test_nothing_changes_when_a_niche_product_is_already_shown():
    approved = [_prod("https://evomag.ro/a", 90), _prod("https://emag.ro/b", 85),
                _prod("https://emag.ro/c", 80), _prod("https://evomag.ro/d", 79)]
    assert S._reserve_specialty_slot(approved, NICHE) == approved[:3]


def test_no_niche_domains_or_few_products_just_truncates():
    approved = [_prod(f"https://emag.ro/{i}", 90 - i) for i in range(5)]
    assert S._reserve_specialty_slot(approved, set()) == approved[:3]
    assert S._reserve_specialty_slot(approved[:2], NICHE) == approved[:2]


# ── parallel passes ──────────────────────────────────────────────────────────

@pytest.fixture
def fakes(monkeypatch):
    calls = {"collect": [], "rank": []}

    async def fake_collect(query, params, domains, **kw):
        calls["collect"].append((tuple(domains or ()), kw.get("max_urls")))
        await asyncio.sleep(0)
        if domains == ["bad.ro"]:
            raise RuntimeError("tavily down")
        return [_page(f"https://{d}/pd/{i}") for d in (domains or ["x.ro"]) for i in range(2)]

    async def fake_rank(scraped, params, city, country, **kw):
        calls["rank"].append((scraped, kw.get("niche_domains")))
        return [{"url": p["url"], "rank": i} for i, p in enumerate(scraped[:3], 1)]

    monkeypatch.setattr(S, "_collect_pages", fake_collect)
    monkeypatch.setattr(S, "_rank_pages", fake_rank)
    return calls


def _run(**kw):
    base = dict(niche=["evomag.ro"], mainstream=["emag.ro"], run_mainstream=True)
    base.update(kw)
    return asyncio.run(S._run_parallel_passes("q", PARAMS, "Bucuresti", "Romania", **base))


def test_both_sides_are_searched_and_merged_into_one_ranking(fakes):
    result = _run()
    assert len(fakes["collect"]) == 2 and len(fakes["rank"]) == 1
    scraped, niche = fakes["rank"][0]
    assert {p["url"].split("/")[2] for p in scraped} == {"evomag.ro", "emag.ro"}
    assert niche == {"evomag.ro"}
    assert len(result) == 3


def test_mainstream_side_is_capped_niche_side_is_not(fakes):
    _run()
    caps = {domains: cap for domains, cap in fakes["collect"]}
    assert caps[("emag.ro",)] == S._MAINSTREAM_MAX_URLS
    assert caps[("evomag.ro",)] is None


def test_one_side_failing_does_not_stop_the_other(fakes):
    result = _run(niche=["bad.ro"])
    assert result and all("emag.ro" in p["url"] for p in result)


def test_duplicate_urls_are_merged(fakes):
    _run(niche=["emag.ro"], mainstream=["emag.ro"])
    scraped, _ = fakes["rank"][0]
    assert len(scraped) == len({p["url"] for p in scraped}) == 2


def test_global_search_skips_mainstream(fakes):
    _run(run_mainstream=False, mainstream=None)
    assert len(fakes["collect"]) == 1 and fakes["collect"][0][0] == ("evomag.ro",)


def test_nothing_to_search_returns_empty(fakes):
    assert _run(niche=None, run_mainstream=False) == []
    assert fakes["rank"] == []


# ── price floor is relaxed when it leaves too few products ───────────────────

def _priced(url, price):
    return {"url": url, "markdown": "x" * 300, "jsonld": {"price": price, "availability": "In Stock"}}


def test_price_floor_relaxed_when_it_leaves_fewer_than_three():
    scraped = [_priced("a", 330), _priced("b", 170), _priced("c", 120), _priced("d", 93), _priced("e", 20)]
    kept = {s["url"] for s in S._pick_contenders(scraped, 800.0, price_floor=200)}
    assert kept == {"a", "b", "c"}  # floor 200 left 1 product; relaxed to 100 keeps 330/170/120


def test_price_floor_kept_when_enough_products_pass():
    scraped = [_priced("a", 330), _priced("b", 300), _priced("c", 250), _priced("d", 150)]
    kept = {s["url"] for s in S._pick_contenders(scraped, 800.0, price_floor=200)}
    assert kept == {"a", "b", "c"}
