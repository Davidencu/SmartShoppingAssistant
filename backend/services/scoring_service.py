"""
Rule-based product scoring — replaces the Gemini scoring call.

Every contender page already carries structured facts extracted by the scraper
(price, currency, availability, rating, review count, delivery time, shipping
cost, seller, image) plus the shop's return-policy text. This module turns those
facts into the same four 0–100 scores and value score the frontend shows, using
fixed, testable rules. No network calls, no API cost, same answer every time.

  value_score = 0.40·cost_efficiency + 0.35·quality_confidence
              + 0.15·logistics       + 0.10·trust

Score anchors (kept from the old Gemini rubric):
  40  = information not found ("unknown", not bad)
  0   = confirmed bad news (over budget)
  100 = confirmed excellent

Hard filters (product is dropped, not scored):
  • explicitly out of stock / discontinued / cannot ship
  • no purchase signal at all (no "In Stock" and no buy button) — usually a
    blog post, brand page or category listing
  • price above 120% of the budget
"""
import logging
import re
from typing import Optional
from urllib.parse import urlparse

from services import retailers_service
from services.scraper_service import _BUY_BUTTON_TEXT_RE

logger = logging.getLogger(__name__)

SCORE_WEIGHTS = {
    "cost_efficiency": 0.40,
    "quality_confidence": 0.35,
    "logistics": 0.15,
    "trust": 0.10,
}

UNKNOWN = 40.0
HARD_BUDGET_LIMIT = 1.20      # drop anything above 120% of the budget
GREAT_VALUE_RATIO = 0.70      # at or below 70% of the budget → full cost score
AT_BUDGET_COST = 50.0         # cost score exactly at the budget ceiling

# Bayesian rating: shrink few-review ratings towards a neutral prior, so
# "4.9 from 3 reviews" doesn't beat "4.6 from 900 reviews".
_PRIOR_RATING = 3.5
_PRIOR_WEIGHT = 20
_RATING_FLOOR, _RATING_TOP = 2.5, 4.7   # adjusted rating mapped linearly to 0..100

COMMUNITY_PICK_BONUS = 10.0

# Approximate conversion to EUR, used only to compare a foreign price with the budget.
_TO_EUR = {
    "EUR": 1.0, "RON": 0.20, "USD": 0.92, "GBP": 1.17, "PLN": 0.23, "CZK": 0.040,
    "HUF": 0.0025, "SEK": 0.087, "NOK": 0.086, "DKK": 0.134, "CHF": 1.04,
    "BGN": 0.51, "CAD": 0.68, "AUD": 0.61, "NZD": 0.56, "JPY": 0.0062,
    "INR": 0.011, "BRL": 0.17, "MXN": 0.050, "ZAR": 0.050,
}

_BAD_AVAILABILITY = ("out of stock", "discontinued", "cannot ship")

_RATING_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*/\s*5(?:\s*\((\d[\d.,\s]*)\s*reviews?\))?", re.I)
_DAYS_RE = re.compile(r"\d+")
_LONG_RETURNS_RE = re.compile(
    r"\b(?:30|60|90|100|365)\s*(?:de\s+)?(?:days?|zile|tage|jours|giorni|d[ií]as|dni|dagen|dias)\b",
    re.I,
)

# Short, plain reasons shown on the product card. Other languages fall back to English.
_TEXT = {
    "en": {
        "great_value": "{price} — well under your {budget} budget",
        "under_budget": "{price}, within your {budget} budget",
        "over_budget": "{price}, slightly over your {budget} budget",
        "price": "{price}",
        "no_price": "price not listed, check it on the shop's page",
        "rating": "rated {rating}/5 from {count} reviews",
        "rating_few": "rated {rating}/5 (only {count} reviews)",
        "rating_only": "rated {rating}/5",
        "no_rating": "no customer reviews found",
        "in_stock": "in stock",
        "delivery": "delivery in {days} days",
        "free_shipping": "free shipping",
        "returns": "{days}-day returns",
        "known_shop": "sold by a known shop",
        "community": "recommended by reviewers",
    },
    "ro": {
        "great_value": "{price} — mult sub bugetul de {budget}",
        "under_budget": "{price}, în bugetul de {budget}",
        "over_budget": "{price}, puțin peste bugetul de {budget}",
        "price": "{price}",
        "no_price": "prețul nu apare, verifică pe pagina magazinului",
        "rating": "nota {rating}/5 din {count} recenzii",
        "rating_few": "nota {rating}/5 (doar {count} recenzii)",
        "rating_only": "nota {rating}/5",
        "no_rating": "nu am găsit recenzii",
        "in_stock": "în stoc",
        "delivery": "livrare în {days} zile",
        "free_shipping": "transport gratuit",
        "returns": "retur în {days} de zile",
        "known_shop": "vândut de un magazin cunoscut",
        "community": "recomandat de recenzori",
    },
}
_LANG_CODES = {"english": "en", "romanian": "ro"}


# ── Fact parsing ─────────────────────────────────────────────────────────────

def _to_float(v) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(re.sub(r"[\s\u00a0]", "", str(v)).replace(",", "."))
    except (TypeError, ValueError):
        return None


def parse_rating(raw) -> tuple[Optional[float], int]:
    """'4.6/5 (312 reviews)' → (4.6, 312). Unparseable → (None, 0)."""
    m = _RATING_RE.search(str(raw or ""))
    if not m:
        return None, 0
    rating = _to_float(m.group(1))
    count = int(re.sub(r"\D", "", m.group(2))) if m.group(2) else 0
    if rating is None or not 0 < rating <= 5:
        return None, 0
    return rating, count


def _max_days(raw) -> Optional[int]:
    """'1–3' → 3, '5' → 5."""
    nums = [int(n) for n in _DAYS_RE.findall(str(raw or ""))]
    return max(nums) if nums else None


def convert(price: float, from_cur: Optional[str], to_cur: Optional[str]) -> Optional[float]:
    """Convert a price between currencies. None if a rate is unknown."""
    a, b = (from_cur or "").upper(), (to_cur or "").upper()
    if not a or not b or a == b:
        return price
    if a not in _TO_EUR or b not in _TO_EUR:
        return None
    return price * _TO_EUR[a] / _TO_EUR[b]


def _domain(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    for prefix in ("www.", "m."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    return host


# ── Hard filters ─────────────────────────────────────────────────────────────

def is_purchasable(record: dict) -> bool:
    """A page needs a positive purchase signal and no explicit negative one."""
    facts = record.get("jsonld") or {}
    if facts.get("page_type") in ("listing", "other"):
        return False  # a category, brand or marketing page, not one product
    avail = (facts.get("availability") or "").lower()
    if any(bad in avail for bad in _BAD_AVAILABILITY):
        return False
    if "in stock" in avail or "pre-order" in avail:
        return True
    if record.get("has_buy_button"):
        return True
    # Pages loaded from scrape_cache don't carry has_buy_button. The page text
    # keeps the text of enabled buy buttons, so look for it there.
    return bool(_BUY_BUTTON_TEXT_RE.search(record.get("markdown") or ""))


# ── The four dimension scores ────────────────────────────────────────────────

def cost_score(price: Optional[float], budget_max: Optional[float]) -> float:
    """
    ≤70% of budget → 100, falling linearly to 50 at the budget,
    0 between 100% and 120% (shown, but flagged), unknown → 40.
    """
    if price is None or not budget_max or budget_max <= 0:
        return UNKNOWN
    r = price / budget_max
    if r <= GREAT_VALUE_RATIO:
        return 100.0
    if r <= 1.0:
        span = 1.0 - GREAT_VALUE_RATIO
        return round(100.0 - (r - GREAT_VALUE_RATIO) / span * (100.0 - AT_BUDGET_COST), 1)
    return 0.0


def quality_score(rating: Optional[float], count: int) -> float:
    """Bayesian-adjusted star rating mapped to 0..100. No rating → 40."""
    if rating is None:
        return UNKNOWN
    adjusted = (rating * count + _PRIOR_RATING * _PRIOR_WEIGHT) / (count + _PRIOR_WEIGHT)
    scaled = (adjusted - _RATING_FLOOR) / (_RATING_TOP - _RATING_FLOOR) * 100.0
    return round(max(0.0, min(100.0, scaled)), 1)


def logistics_score(facts: dict, is_global: bool) -> float:
    """Delivery speed and shipping cost from the page's own structured data."""
    days = _max_days(facts.get("delivery_days"))
    shipping = _to_float(facts.get("shipping_cost"))
    in_stock = "in stock" in (facts.get("availability") or "").lower()

    if days is None:
        score = 50.0 if in_stock else UNKNOWN
    elif is_global:
        score = 85.0 if days <= 7 else 70.0
    elif days <= 1:
        score = 100.0
    elif days <= 3:
        score = 85.0
    elif days <= 5:
        score = 70.0
    else:
        score = 55.0

    if shipping == 0:
        score += 10.0
    return min(100.0, score)


def trust_score(tier: Optional[str], return_text: Optional[str]) -> float:
    """Known shop from supported_retailers ('mainstream'/'niche'/None) + a generous return policy."""
    score = {"mainstream": 80.0, "niche": 70.0}.get(tier, UNKNOWN)
    if return_text:
        score += 20.0 if _LONG_RETURNS_RE.search(return_text) else 10.0
    return min(100.0, score)


def value_score(scores: dict) -> float:
    return round(sum(scores[k] * w for k, w in SCORE_WEIGHTS.items()), 1)


# ── Reasoning text ───────────────────────────────────────────────────────────

def _lang(user_language: str) -> dict:
    code = _LANG_CODES.get((user_language or "").strip().lower(), (user_language or "").lower()[:2])
    return _TEXT.get(code, _TEXT["en"])


def _money(amount: float, currency: Optional[str]) -> str:
    return f"{amount:,.0f} {currency or ''}".replace(",", " ").strip()


def _reasoning(t: dict, *, price, currency, budget_max, budget_currency, ratio,
               rating, count, facts, return_text, tier, community) -> str:
    parts: list[str] = []
    if price is None:
        parts.append(t["no_price"])
    else:
        p = _money(price, currency)
        if budget_max and ratio is not None:
            b = _money(budget_max, budget_currency)
            key = "great_value" if ratio <= GREAT_VALUE_RATIO else ("under_budget" if ratio <= 1 else "over_budget")
            parts.append(t[key].format(price=p, budget=b))
        else:
            parts.append(t["price"].format(price=p))

    if rating is None:
        parts.append(t["no_rating"])
    elif count:
        key = "rating" if count >= _PRIOR_WEIGHT else "rating_few"
        parts.append(t[key].format(rating=f"{rating:g}", count=count))
    else:
        parts.append(t["rating_only"].format(rating=f"{rating:g}"))

    if "in stock" in (facts.get("availability") or "").lower():
        parts.append(t["in_stock"])
    if facts.get("delivery_days"):
        parts.append(t["delivery"].format(days=facts["delivery_days"]))
    if _to_float(facts.get("shipping_cost")) == 0:
        parts.append(t["free_shipping"])
    if return_text and (m := _LONG_RETURNS_RE.search(return_text)):
        parts.append(t["returns"].format(days=re.match(r"\d+", m.group(0)).group(0)))
    if tier:
        parts.append(t["known_shop"])
    if community:
        parts.append(t["community"])

    text = "; ".join(parts)
    return text[:1].upper() + text[1:] + "."


# ── Public API (same signature as the old Gemini scorer) ─────────────────────

def score_and_rank_products(
    scraped_results: list[dict],
    search_description: str,
    budget_max: Optional[float],
    budget_currency: Optional[str],
    city: str = "",
    country: str = "",
    is_global: bool = False,
    user_language: str = "English",
    community_picks: list[str] | None = None,
    limit: int = 3,
) -> list[dict]:
    """
    Score every contender with fixed rules and return the best `limit` (default 3), ranked.
    Output items have the shape the router and frontend expect:
      rank, title, url, price, currency, image_url, scores{4}, value_score, reasoning
    Runs synchronously and does no I/O beyond the in-memory shop list.
    """
    t = _lang(user_language)
    picks = [p.lower() for p in (community_picks or []) if p]
    ranked: list[dict] = []
    dropped: dict[str, int] = {}

    def _drop(reason: str) -> None:
        dropped[reason] = dropped.get(reason, 0) + 1

    for rec in scraped_results:
        url = rec.get("url") or ""
        if not url.startswith("http"):
            _drop("bad_url")
            continue
        if not is_purchasable(rec):
            _drop("not_purchasable")
            continue

        facts = rec.get("jsonld") or {}
        price = _to_float(facts.get("price"))
        currency = facts.get("currency") or budget_currency

        # Compare with the budget in the budget's currency.
        compare = convert(price, currency, budget_currency) if price is not None else None
        ratio = compare / budget_max if (compare is not None and budget_max) else None
        if ratio is not None and ratio > HARD_BUDGET_LIMIT:
            _drop("over_budget")
            continue

        title = facts.get("name") or rec.get("title") or url
        rating, count = parse_rating(facts.get("rating"))
        community = any(p in title.lower() for p in picks)
        return_text = rec.get("return_policy_text")
        tier = retailers_service.get_retailer_tier(_domain(url))

        scores = {
            "cost_efficiency": cost_score(compare, budget_max),
            "quality_confidence": min(
                100.0, quality_score(rating, count) + (COMMUNITY_PICK_BONUS if community else 0.0)
            ),
            "logistics": logistics_score(facts, is_global),
            "trust": trust_score(tier, return_text),
        }
        ranked.append({
            "_reviews": count,
            "title": title,
            "url": url,
            "price": price,
            "currency": currency if price is not None else None,
            "image_url": facts.get("image"),
            "scores": scores,
            "value_score": value_score(scores),
            "reasoning": _reasoning(
                t, price=price, currency=currency, budget_max=budget_max,
                budget_currency=budget_currency, ratio=ratio, rating=rating, count=count,
                facts=facts, return_text=return_text, tier=tier, community=community,
            ),
        })

    # Best value first; ties go to the product with more reviews, then the cheaper one.
    ranked.sort(key=lambda p: (
        -p["value_score"],
        -p["_reviews"],
        p["price"] if p["price"] is not None else float("inf"),
    ))
    for i, p in enumerate(ranked, 1):
        p["rank"] = i
        del p["_reviews"]

    logger.info(
        "[SCORING] rules: %d scored, dropped %s — top: %s",
        len(ranked), dropped or "none",
        [(p["title"][:30], p["value_score"]) for p in ranked[:3]],
    )
    return ranked[:limit]
