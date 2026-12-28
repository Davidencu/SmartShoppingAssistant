"""
Live test of the catalog flow across product categories, not only electronics.

It runs the REAL pipeline: SerpApi, the shop pages through the scraper and proxy,
Supabase (catalog tables, migration 013) and OpenAI (product-type check).

  Cost: about 4 SerpApi calls per scenario (1 search + 3 product lookups); repeats
  are free. The monthly guard (SERPAPI_MONTHLY_LIMIT) still applies.

Run:
    RUN_CATALOG_LIVE_TESTS=1 python -m pytest tests/live/test_catalog_live.py -m live -s -v

Every scenario is run once and shared by the tests below. With -s a one-line report
per scenario is printed (products, shops, how many prices were read on the shop's own
page, SerpApi calls used), which is the quick way to see how a category performs.
"""
import os
import re
from dataclasses import dataclass, field

import pytest

from models.search import IntentParams

pytestmark = pytest.mark.live


@dataclass(frozen=True)
class Scenario:
    id: str
    category: str                 # label for the report
    query: str                    # what the intent step would send to SerpApi (Romanian)
    budget: float                 # RON
    title_words: tuple[str, ...]  # a result title must contain one of these (type check)
    min_results: int = 1
    notes: str = ""


SCENARIOS = [
    # ── Electronics / appliances (the earlier tests) ─────────────────────────
    Scenario("headphones", "electronics", "casti noise cancelling over ear", 800,
             ("casti", "căști", "headphones", "headset")),
    Scenario("fridge", "appliances", "frigider cu congelator", 2500,
             ("frigider", "combina", "combină", "refrigerator")),
    # ── Other categories ─────────────────────────────────────────────────────
    Scenario("running_shoes", "fashion", "adidasi barbati alergare", 400,
             ("adidas", "pantofi", "incaltaminte", "încălțăminte", "sneakers", "running", "alergare", "nike")),
    Scenario("winter_jacket", "fashion", "geaca de iarna barbati", 500,
             ("geaca", "geacă", "jacket", "parka", "puffer")),
    Scenario("book", "books", "Harry Potter si piatra filozofala carte", 80,
             ("harry potter", "piatra", "carte", "book")),
    Scenario("mountain_bike", "sport", "bicicleta mountain bike 29 inch", 2500,
             ("bicicleta", "bicicletă", "bike", "mtb")),
    Scenario("dumbbells", "sport", "gantere reglabile", 400,
             ("gantere", "ganteră", "dumbbell", "haltere", "set")),
    Scenario("dog_food", "pet", "hrana uscata caini royal canin", 300,
             ("hrana", "hrană", "caini", "câini", "dog", "royal canin", "croquette")),
    Scenario("gaming_desk", "furniture", "birou gaming", 900,
             ("birou", "desk", "masa", "masă")),
    Scenario("perfume", "beauty", "parfum barbati 100 ml", 400,
             ("parfum", "apa de toaleta", "apă de toaletă", "eau de", "edt", "edp", "perfume")),
    Scenario("lego", "toys", "lego technic", 500,
             ("lego",)),
    Scenario("cordless_drill", "diy", "bormasina cu acumulator", 500,
             ("bormasina", "bormașină", "masina de gaurit", "mașină de găurit", "drill", "surubelnita",
              "șurubelniță", "acumulator", "bosch", "makita", "dewalt")),
]

# Different wording, same meaning: must be answered from the catalog without SerpApi.
REPEATS = [
    ("headphones", "Căști noise cancelling over-ear", 800),     # same words after normalising
    ("headphones", "casti noise cancelling over ear", 400),     # same query, smaller budget
    ("running_shoes", "adidasi alergare barbati", 400),         # reordered words
]

_cache: dict[str, dict] = {}


def _require_live():
    if not os.environ.get("RUN_CATALOG_LIVE_TESTS"):
        pytest.skip("Set RUN_CATALOG_LIVE_TESTS=1 to run the catalog live tests (uses SerpApi calls)")
    from core.config import settings
    missing = [n for n, v in (("SERPAPI_API_KEY", settings.serpapi_api_key),
                              ("OPENAI_API_KEY", settings.openai_api_key)) if not v]
    if missing:
        pytest.skip(f"Missing: {', '.join(missing)}")
    from services import serpapi_service
    if serpapi_service.usage_this_month() is None:
        pytest.skip("SerpApi usage counter unreadable (is migration 013 applied?)")


def _params(category: str, query: str, budget: float) -> IntentParams:
    return IntentParams(category=category, preference=query, budget=f"under {budget:g} RON",
                        budget_max=float(budget), budget_currency="RON")


async def _embedding(text: str):
    import asyncio
    from services import catalog_service, gemini_service
    try:
        return await asyncio.to_thread(gemini_service.generate_embedding, catalog_service.normalize_query(text))
    except Exception:
        return None


async def _run(query: str, category: str, budget: float) -> dict:
    """One catalog-flow run; returns the products and how many SerpApi calls it used."""
    import time
    from routers import search as S
    from services import serpapi_service

    used0 = serpapi_service.usage_this_month()
    t0 = time.time()
    products = await S._run_catalog_flow(
        query, _params(category, query, budget), "Bucuresti", "Romania", "ro",
        await _embedding(query), None, user_language="Romanian",
    )
    return {
        "products": products,
        "serpapi_calls": serpapi_service.usage_this_month() - used0,
        "seconds": time.time() - t0,
    }


async def _scenario(sc: Scenario) -> dict:
    _require_live()
    if sc.id not in _cache:
        _cache[sc.id] = await _run(sc.query, sc.category, sc.budget)
        r = _cache[sc.id]
        shops = sorted({p["url"].split("/")[2].removeprefix("www.") for p in r["products"]})
        unverified = sum(1 for p in r["products"] if "Google" in (p.get("reasoning") or ""))
        print(f"\n[{sc.category:11}] {sc.id:14} products={len(r['products'])} "
              f"unverified={unverified} shops={shops} serpapi_calls={r['serpapi_calls']} {r['seconds']:.0f}s")
    return _cache[sc.id]


def _ids(items):
    return [s.id for s in items]


@pytest.mark.parametrize("sc", SCENARIOS, ids=_ids(SCENARIOS))
class TestCatalogAcrossCategories:
    async def test_returns_at_least_the_minimum_number_of_products(self, sc):
        r = await _scenario(sc)
        assert len(r["products"]) >= sc.min_results, (
            f"{sc.category}/{sc.id}: {len(r['products'])} product(s). If the shops that sell this "
            f"are not in supported_retailers, add them (shop gap), otherwise look at the logs."
        )

    async def test_products_are_well_formed_and_within_budget(self, sc):
        r = await _scenario(sc)
        for p in r["products"]:
            assert p["url"].startswith("https://") and "google." not in p["url"].split("/")[2], p["url"]
            assert p["title"].strip(), p
            assert p["price"] and p["price"] > 0, p
            assert p["currency"] == "RON" or p["currency"] is None, p
            # the scorer hard-drops anything above 120% of the budget
            assert p["price"] <= sc.budget * 1.25, f"{p['title'][:50]} costs {p['price']} > budget {sc.budget}"

    async def test_titles_match_the_product_type(self, sc):
        r = await _scenario(sc)
        if not r["products"]:
            pytest.skip("no products to check")
        wrong = [p["title"][:70] for p in r["products"]
                 if not any(w in p["title"].lower() for w in sc.title_words)]
        assert not wrong, f"titles that do not look like '{sc.id}': {wrong}"

    async def test_new_query_stays_within_the_serpapi_call_budget(self, sc):
        from core.config import settings
        r = await _scenario(sc)
        assert r["serpapi_calls"] <= settings.catalog_lookups_per_query + 1

    async def test_at_least_one_product_was_read_on_the_shop_page(self, sc):
        r = await _scenario(sc)
        if not r["products"]:
            pytest.skip("no products to check")
        verified = [p for p in r["products"] if "Google" not in (p.get("reasoning") or "")]
        assert verified, "every result carries Google's price only; no shop page could be read"


class TestKnownQueriesNeedNoSerpApi:
    @pytest.mark.parametrize("base_id,wording,budget", REPEATS, ids=[f"{b}:{w[:24]}" for b, w, _ in REPEATS])
    async def test_repeat_is_answered_from_the_catalog(self, base_id, wording, budget):
        base = next(s for s in SCENARIOS if s.id == base_id)
        first = await _scenario(base)
        if not first["products"]:
            pytest.skip("base scenario returned nothing")
        again = await _run(wording, base.category, budget)
        print(f"\n[repeat] {wording!r} budget {budget:g}: products={len(again['products'])} "
              f"serpapi_calls={again['serpapi_calls']} {again['seconds']:.0f}s")
        assert again["serpapi_calls"] == 0, "a known query must not call SerpApi"
        assert again["products"], "the catalog should answer a known query"
        assert again["seconds"] < 60
