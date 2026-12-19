"""
Rule-based scorer (services/scoring_service.py), which replaced the Gemini scoring call.
Pure functions — no network, no LLM.
"""
import pytest

from services import scoring_service as sc


@pytest.fixture(autouse=True)
def _known_shops(mocker):
    """emag.ro is a known mainstream shop, pcgarage.ro a known niche shop, the rest unknown."""
    tiers = {"emag.ro": "mainstream", "pcgarage.ro": "niche"}
    mocker.patch.object(sc.retailers_service, "get_retailer_tier", side_effect=lambda d: tiers.get(d))


def _rec(url="https://emag.ro/produs-123456", price=None, currency="RON", rating=None,
         availability="In Stock", buy_button=False, markdown="", name=None, **facts):
    jsonld = {k: v for k, v in {
        "price": price, "currency": currency, "rating": rating,
        "availability": availability, "name": name,
    }.items() if v is not None}
    jsonld.update(facts)
    return {"url": url, "title": "Tavily title", "jsonld": jsonld,
            "has_buy_button": buy_button, "markdown": markdown}


def _score(records, budget=1000.0, currency="RON", **kw):
    return sc.score_and_rank_products(records, "test", budget, currency, **kw)


# ── Parsing helpers ──────────────────────────────────────────────────────────

class TestParsing:
    @pytest.mark.parametrize("raw,expected", [
        ("4.6/5 (312 reviews)", (4.6, 312)),
        ("4,5/5 (1 234 reviews)", (4.5, 1234)),
        ("4.7/5", (4.7, 0)),
        ("garbage", (None, 0)),
        (None, (None, 0)),
        ("7/5 (10 reviews)", (None, 0)),   # impossible rating
    ])
    def test_parse_rating(self, raw, expected):
        assert sc.parse_rating(raw) == expected

    def test_currency_conversion(self):
        assert sc.convert(100.0, "RON", "RON") == 100.0
        assert sc.convert(100.0, "EUR", "RON") == pytest.approx(500.0)
        assert sc.convert(100.0, "XYZ", "RON") is None
        assert sc.convert(100.0, None, "RON") == 100.0


# ── Dimension scores ─────────────────────────────────────────────────────────

class TestCostScore:
    def test_anchors(self):
        assert sc.cost_score(None, 1000) == 40.0          # price unknown
        assert sc.cost_score(500, None) == 40.0           # no budget
        assert sc.cost_score(700, 1000) == 100.0          # ≤70% → full marks
        assert sc.cost_score(1000, 1000) == 50.0          # at the budget
        assert sc.cost_score(1100, 1000) == 0.0           # over budget (but within 120%)

    def test_cheaper_is_never_worse(self):
        prices = range(300, 1001, 50)
        scores = [sc.cost_score(p, 1000) for p in prices]
        assert scores == sorted(scores, reverse=True)


class TestQualityScore:
    def test_no_rating_is_unknown(self):
        assert sc.quality_score(None, 0) == 40.0

    def test_many_reviews_beat_few_perfect_reviews(self):
        # 4.9 from 3 reviews must not beat 4.6 from 900 reviews.
        assert sc.quality_score(4.6, 900) > sc.quality_score(4.9, 3)

    def test_more_stars_with_same_reviews_is_better(self):
        assert sc.quality_score(4.8, 200) > sc.quality_score(4.2, 200)

    def test_bounded(self):
        assert sc.quality_score(5.0, 100_000) == 100.0
        assert sc.quality_score(1.0, 100_000) == 0.0


class TestLogisticsScore:
    @pytest.mark.parametrize("days,expected", [("1", 100), ("1–3", 85), ("5", 70), ("10", 55)])
    def test_delivery_speed(self, days, expected):
        assert sc.logistics_score({"delivery_days": days}, is_global=False) == expected

    def test_unknown_delivery(self):
        assert sc.logistics_score({}, is_global=False) == 40.0
        assert sc.logistics_score({"availability": "In Stock"}, is_global=False) == 50.0

    def test_free_shipping_bonus_is_capped(self):
        assert sc.logistics_score({"delivery_days": "3", "shipping_cost": 0}, False) == 95.0
        assert sc.logistics_score({"delivery_days": "1", "shipping_cost": 0}, False) == 100.0

    def test_global_mode_is_lenient_on_long_delivery(self):
        assert sc.logistics_score({"delivery_days": "10"}, is_global=True) == 70.0


class TestTrustScore:
    def test_known_shops(self):
        assert sc.trust_score("mainstream", None) == 80.0
        assert sc.trust_score("niche", None) == 70.0
        assert sc.trust_score(None, None) == 40.0

    def test_return_policy(self):
        assert sc.trust_score(None, "Returns accepted.") == 50.0
        assert sc.trust_score(None, "Retur gratuit în 30 de zile.") == 60.0
        assert sc.trust_score("mainstream", "30 days free returns") == 100.0


# ── Hard filters ─────────────────────────────────────────────────────────────

class TestFilters:
    def test_out_of_stock_dropped(self):
        assert _score([_rec(price=500, availability="Out of Stock")]) == []

    def test_cannot_ship_dropped(self):
        assert _score([_rec(price=500, availability="Cannot Ship")]) == []

    def test_no_purchase_signal_dropped(self):
        # No availability, no buy button, no buy text — a blog post or category page.
        assert _score([_rec(price=500, availability=None)]) == []

    def test_buy_button_is_enough(self):
        assert len(_score([_rec(price=500, availability=None, buy_button=True)])) == 1

    def test_buy_text_in_cached_page_is_enough(self):
        # Pages served from scrape_cache have no has_buy_button flag.
        rec = _rec(price=500, availability=None, markdown="Laptop ... Adaugă în coș ...")
        assert len(_score([rec])) == 1

    def test_over_120_percent_dropped_but_115_kept(self):
        assert _score([_rec(price=1250)]) == []
        kept = _score([_rec(price=1150)])
        assert len(kept) == 1 and kept[0]["scores"]["cost_efficiency"] == 0.0

    def test_non_http_url_dropped(self):
        assert _score([_rec(url="javascript:alert(1)", price=500)]) == []


# ── Ranking ──────────────────────────────────────────────────────────────────

class TestRanking:
    def test_output_shape_matches_frontend(self):
        out = _score([_rec(price=600, rating="4.5/5 (120 reviews)", name="Phone X",
                           image="https://img/x.jpg")])
        p = out[0]
        assert set(p) == {"rank", "title", "url", "price", "currency", "image_url",
                          "scores", "value_score", "reasoning"}
        assert set(p["scores"]) == {"cost_efficiency", "quality_confidence", "logistics", "trust"}
        assert p["title"] == "Phone X"            # JSON-LD name preferred over Tavily title
        assert p["image_url"] == "https://img/x.jpg"
        assert p["rank"] == 1

    def test_value_score_uses_weights(self):
        p = _score([_rec(price=600, rating="4.5/5 (120 reviews)")])[0]
        s = p["scores"]
        assert p["value_score"] == round(
            s["cost_efficiency"] * 0.40 + s["quality_confidence"] * 0.35
            + s["logistics"] * 0.15 + s["trust"] * 0.10, 1)

    def test_sorted_ranked_and_capped_at_three(self):
        recs = [_rec(url=f"https://emag.ro/p-{i}00000", price=300 + i * 100,
                     rating="4.5/5 (100 reviews)") for i in range(6)]
        out = _score(recs)
        assert len(out) == 3
        assert [p["rank"] for p in out] == [1, 2, 3]
        assert [p["value_score"] for p in out] == sorted((p["value_score"] for p in out), reverse=True)
        assert out[0]["price"] == 300.0

    def test_half_budget_beats_near_budget_with_better_reviews(self):
        cheap = _rec(url="https://emag.ro/cheap-111111", price=150, rating="4.3/5 (150 reviews)")
        premium = _rec(url="https://emag.ro/premium-222222", price=290, rating="4.7/5 (400 reviews)")
        out = _score([premium, cheap], budget=300)
        assert out[0]["url"] == cheap["url"]

    def test_deterministic(self):
        recs = [_rec(url=f"https://emag.ro/p-{i}00000", price=400 + i * 37,
                     rating=f"4.{i}/5 ({i * 30} reviews)") for i in range(5)]
        assert _score(recs) == _score(list(reversed(recs)))

    def test_tie_broken_by_review_count(self):
        # Both reach the 100 quality cap, so value scores tie; more reviews wins.
        a = _rec(url="https://emag.ro/a-111111", price=500, rating="5.0/5 (1000 reviews)")
        b = _rec(url="https://emag.ro/b-222222", price=500, rating="5.0/5 (2000 reviews)")
        out = _score([a, b])
        assert out[0]["value_score"] == out[1]["value_score"]
        assert out[0]["url"] == b["url"]

    def test_community_pick_bonus(self):
        rec = _rec(price=600, rating="4.0/5 (50 reviews)", name="Sony WH-1000XM5 Black")
        plain = _score([rec])[0]["scores"]["quality_confidence"]
        boosted = _score([rec], community_picks=["Sony WH-1000XM5"])[0]["scores"]["quality_confidence"]
        assert boosted == pytest.approx(plain + sc.COMMUNITY_PICK_BONUS)

    def test_foreign_price_compared_in_budget_currency(self):
        # 150 EUR ≈ 750 RON → 75% of a 1000 RON budget, shown in its own currency.
        p = _score([_rec(price=150, currency="EUR")], budget=1000, currency="RON")[0]
        assert p["currency"] == "EUR" and p["price"] == 150.0
        assert 80 < p["scores"]["cost_efficiency"] < 100

    def test_unknown_price_kept_with_unknown_cost(self):
        p = _score([_rec(price=None)])[0]
        assert p["price"] is None and p["currency"] is None
        assert p["scores"]["cost_efficiency"] == 40.0

    def test_empty_input(self):
        assert _score([]) == []


# ── Reasoning text ───────────────────────────────────────────────────────────

class TestReasoning:
    def test_english(self):
        p = _score([_rec(price=600, rating="4.5/5 (120 reviews)", delivery_days="1–3",
                         shipping_cost=0)], user_language="English")[0]
        r = p["reasoning"]
        assert "600 RON" in r and "1 000 RON" in r
        assert "4.5/5 from 120 reviews" in r
        assert "delivery in 1–3 days" in r and "free shipping" in r
        assert "known shop" in r
        assert r.endswith(".")

    def test_romanian(self):
        r = _score([_rec(price=600, rating="4.5/5 (120 reviews)")], user_language="Romanian")[0]["reasoning"]
        assert "în stoc" in r and "recenzii" in r

    def test_unsupported_language_falls_back_to_english(self):
        r = _score([_rec(price=600)], user_language="Klingon")[0]["reasoning"]
        assert "no customer reviews found" in r

    def test_mentions_missing_price_and_few_reviews(self):
        r = _score([_rec(price=None, rating="4.9/5 (3 reviews)")])[0]["reasoning"]
        assert "price not listed" in r.lower()
        assert "only 3 reviews" in r
