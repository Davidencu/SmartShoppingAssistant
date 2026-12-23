import asyncio
import json
import logging
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from models.search import ChatRequest, ChatResponse, IntentParams, Product, ProductScores
from routers.auth import get_current_user, require_admin
from core.config import settings
from services import catalog_pipeline, catalog_service, serpapi_service
from services import (
    cache_service, gemini_service, openai_router, retailers_service, scoring_service,
    scraper_service, tavily_service,
)
from services.scraper_service import is_likely_product_url
from services.supabase_service import get_supabase_admin

router = APIRouter(prefix="/search", tags=["search"])
logger = logging.getLogger(__name__)

# ── Store display names ───────────────────────────────────────────────────────
# Maps bare domain → human-readable store name shown in the UI status messages.
# Domains not listed here fall back to the raw domain string, so the app works
# for any retailer on Earth without needing to register it here first.
# Add entries freely — the only effect is on the status message text.
_STORE_NAMES: dict[str, str] = {
    # ── Romania ──────────────────────────────────────────────────────────────
    "emag.ro":              "eMAG",
    "altex.ro":             "Altex",
    "pcgarage.ro":          "PC Garage",
    "flanco.ro":            "Flanco",
    "cel.ro":               "CEL",
    "elefant.ro":           "Elefant",
    "dedeman.ro":           "Dedeman",
    "carrefour.ro":         "Carrefour",
    "mediagalaxy.ro":       "Media Galaxy",
    "auchan.ro":            "Auchan",
    "decathlon.ro":         "Decathlon",
    "sportguru.ro":         "Sport Guru",
    "hervis.ro":            "Hervis",
    "watchshop.ro":         "Watch Shop",
    "bb-shop.ro":           "B&B Shop",
    "zara.com":             "Zara",
    # ── Amazon (all regions) ─────────────────────────────────────────────────
    "amazon.com":           "Amazon",
    "amazon.de":            "Amazon DE",
    "amazon.co.uk":         "Amazon UK",
    "amazon.fr":            "Amazon FR",
    "amazon.it":            "Amazon IT",
    "amazon.es":            "Amazon ES",
    "amazon.pl":            "Amazon PL",
    "amazon.nl":            "Amazon NL",
    "amazon.ca":            "Amazon CA",
    "amazon.com.au":        "Amazon AU",
    "amazon.in":            "Amazon IN",
    "amazon.co.jp":         "Amazon JP",
    # ── eBay ─────────────────────────────────────────────────────────────────
    "ebay.com":             "eBay",
    "ebay.co.uk":           "eBay UK",
    "ebay.de":              "eBay DE",
    "ebay.fr":              "eBay FR",
    "ebay.it":              "eBay IT",
    "ebay.es":              "eBay ES",
    # ── North America ────────────────────────────────────────────────────────
    "walmart.com":          "Walmart",
    "target.com":           "Target",
    "bestbuy.com":          "Best Buy",
    "newegg.com":           "Newegg",
    "bhphotovideo.com":     "B&H Photo",
    "adorama.com":          "Adorama",
    "costco.com":           "Costco",
    "macys.com":            "Macy's",
    "nordstrom.com":        "Nordstrom",
    "apple.com":            "Apple",
    "nike.com":             "Nike",
    "adidas.com":           "Adidas",
    # ── Germany ──────────────────────────────────────────────────────────────
    "mediamarkt.de":        "MediaMarkt",
    "saturn.de":            "Saturn",
    "otto.de":              "Otto",
    "zalando.de":           "Zalando",
    "alternate.de":         "Alternate",
    "notebooksbilliger.de": "Notebooksbilliger",
    # ── France ───────────────────────────────────────────────────────────────
    "fnac.fr":              "Fnac",
    "cdiscount.com":        "Cdiscount",
    "darty.com":            "Darty",
    "boulanger.com":        "Boulanger",
    # ── Spain ────────────────────────────────────────────────────────────────
    "pccomponentes.com":    "PC Componentes",
    "mediamarkt.es":        "MediaMarkt ES",
    # ── Italy ────────────────────────────────────────────────────────────────
    "mediaworld.it":        "MediaWorld",
    "unieuro.it":           "Unieuro",
    # ── Poland ───────────────────────────────────────────────────────────────
    "allegro.pl":           "Allegro",
    "morele.net":           "Morele",
    "x-kom.pl":             "x-kom",
    # ── Czech / Slovakia ─────────────────────────────────────────────────────
    "alza.cz":              "Alza",
    "alza.sk":              "Alza SK",
    # ── Netherlands / Belgium ────────────────────────────────────────────────
    "coolblue.nl":          "Coolblue",
    "bol.com":              "bol.com",
    "mediamarkt.nl":        "MediaMarkt NL",
    # ── UK ───────────────────────────────────────────────────────────────────
    "currys.co.uk":         "Currys",
    "argos.co.uk":          "Argos",
    "johnlewis.com":        "John Lewis",
    "asos.com":             "ASOS",
    # ── Global fashion / sport ───────────────────────────────────────────────
    "zalando.com":          "Zalando",
    "hm.com":               "H&M",
    "uniqlo.com":           "Uniqlo",
    "decathlon.com":        "Decathlon",
}


def _store_name(domain: str) -> str:
    """Pretty display name for a domain, falling back to the domain itself."""
    return _STORE_NAMES.get(domain, domain)


# ── Country → language (for initial status message before Gemini replies) ─────
_COUNTRY_LANGUAGE: dict[str, str] = {
    "romania": "Romanian", "ro": "Romanian",
    "germany": "German", "deutschland": "German", "de": "German",
    "france": "French", "fr": "French",
    "italy": "Italian", "italia": "Italian", "it": "Italian",
    "spain": "Spanish", "españa": "Spanish", "es": "Spanish",
    "poland": "Polish", "polska": "Polish", "pl": "Polish",
    "netherlands": "Dutch", "holland": "Dutch", "nederland": "Dutch", "nl": "Dutch",
    "belgium": "Dutch", "be": "Dutch",
    "portugal": "Portuguese", "pt": "Portuguese",
    "brazil": "Portuguese", "brasil": "Portuguese", "br": "Portuguese",
    "czech republic": "Czech", "czechia": "Czech", "cz": "Czech",
    "slovakia": "Slovak", "sk": "Slovak",
    "hungary": "Hungarian", "hu": "Hungarian",
    "sweden": "Swedish", "sverige": "Swedish", "se": "Swedish",
    "norway": "Norwegian", "norge": "Norwegian", "no": "Norwegian",
    "denmark": "Danish", "danmark": "Danish", "dk": "Danish",
    "finland": "Finnish", "suomi": "Finnish", "fi": "Finnish",
    "greece": "Greek", "gr": "Greek",
    "turkey": "Turkish", "tr": "Turkish",
    "russia": "Russian", "ru": "Russian",
    "japan": "Japanese", "jp": "Japanese",
    "china": "Chinese", "cn": "Chinese",
    "south korea": "Korean", "kr": "Korean",
    "united states": "English", "us": "English",
    "united kingdom": "English", "uk": "English", "gb": "English",
    "australia": "English", "au": "English",
    "canada": "English", "ca": "English",
    "new zealand": "English", "nz": "English",
    "ireland": "English", "ie": "English",
    "india": "English", "in": "English",
    "south africa": "English", "za": "English",
}

# ISO 639-1 code → language name (returned by Gemini classify_intent)
_ISO_TO_LANGUAGE: dict[str, str] = {
    "en": "English", "ro": "Romanian", "de": "German", "fr": "French",
    "it": "Italian", "es": "Spanish", "pl": "Polish", "nl": "Dutch",
    "pt": "Portuguese", "cs": "Czech", "sk": "Slovak", "hu": "Hungarian",
    "sv": "Swedish", "no": "Norwegian", "da": "Danish", "fi": "Finnish",
    "el": "Greek", "tr": "Turkish", "ru": "Russian", "ja": "Japanese",
    "zh": "Chinese", "ko": "Korean", "ar": "Arabic", "hi": "Hindi",
}

# Translated status messages keyed by ISO 639-1 code then message key
_STATUS_I18N: dict[str, dict[str, str]] = {
    "en": {
        "intent":           "Classifying intent...",
        "researching":      "Researching community recommendations...",
        "cache":            "Checking cache...",
        "search":           "Searching for products...",
        "found_pages":      "Found {n} page{s} — opening {stores}...",
        "browsed":          "Browsed {store} ({done}/{total})",
        "found_prods":      "Found {n} product{s} within budget — calculating scores...",
        "scoring":          "Scoring with AI...",
        "mainstream_try":   "Nothing in specialty stores — trying mainstream retailers...",
        "global":           "Trying global search...",
        "suggestions":      "Generating suggestions...",
        "results_header":   "Here are the top products ranked by value score:",
        "fallback": (
            "I couldn't find this product on local retailers — all results were "
            "out of stock or didn't meet your criteria. "
            "Here are the best options I found from global shops:"
        ),
    },
    "ro": {
        "intent":           "Clasificăm intenția...",
        "researching":      "Cercetăm recomandările comunității...",
        "cache":            "Verificăm cache-ul...",
        "search":           "Căutăm produse...",
        "found_pages":      "Am găsit {n} pagini — deschidem {stores}...",
        "browsed":          "Am navigat pe {store} ({done}/{total})",
        "found_prods":      "Am găsit {n} produse în buget — calculăm scorurile...",
        "scoring":          "Scorăm cu AI...",
        "mainstream_try":   "Nimic în magazine specializate — încercăm magazinele mari...",
        "global":           "Încercăm căutarea globală...",
        "suggestions":      "Generăm sugestii...",
        "results_header":   "Iată cele mai bune produse clasate după scorul de valoare:",
        "fallback": (
            "Nu am găsit acest produs la magazinele locale — toate rezultatele "
            "erau epuizate sau nu corespundeau criteriilor tale. "
            "Iată cele mai bune opțiuni găsite în magazinele internaționale:"
        ),
    },
    "de": {
        "intent":           "Intent wird klassifiziert...",
        "researching":      "Community-Empfehlungen werden recherchiert...",
        "cache":            "Cache wird geprüft...",
        "search":           "Produkte werden gesucht...",
        "found_pages":      "{n} Seiten gefunden — {stores} wird geöffnet...",
        "browsed":          "{store} durchsucht ({done}/{total})",
        "found_prods":      "{n} Produkte im Budget — Bewertungen werden berechnet...",
        "scoring":          "KI-Bewertung läuft...",
        "mainstream_try":   "Nichts bei Fachhändlern — große Händler werden versucht...",
        "global":           "Globale Suche wird versucht...",
        "suggestions":      "Vorschläge werden generiert...",
        "results_header":   "Hier sind die besten Produkte nach Wert-Score:",
        "fallback": (
            "Ich konnte dieses Produkt bei lokalen Händlern nicht finden — "
            "alle Ergebnisse waren ausverkauft oder entsprachen nicht deinen Kriterien. "
            "Hier sind die besten Optionen aus internationalen Shops:"
        ),
    },
    "fr": {
        "intent":           "Classification de l'intention...",
        "researching":      "Recherche de recommandations de la communauté...",
        "cache":            "Vérification du cache...",
        "search":           "Recherche de produits...",
        "found_pages":      "{n} pages trouvées — ouverture de {stores}...",
        "browsed":          "{store} parcouru ({done}/{total})",
        "found_prods":      "{n} produits dans le budget — calcul des scores...",
        "scoring":          "Notation par IA...",
        "mainstream_try":   "Rien chez les spécialistes — essai des grands distributeurs...",
        "global":           "Tentative de recherche mondiale...",
        "suggestions":      "Génération de suggestions...",
        "results_header":   "Voici les meilleurs produits classés par score de valeur :",
        "fallback": (
            "Je n'ai pas trouvé ce produit chez les revendeurs locaux — tous les résultats "
            "étaient épuisés ou ne correspondaient pas à vos critères. "
            "Voici les meilleures options trouvées dans les boutiques mondiales :"
        ),
    },
    "it": {
        "intent":           "Classificazione dell'intenzione...",
        "researching":      "Ricerca delle raccomandazioni della community...",
        "cache":            "Controllo della cache...",
        "search":           "Ricerca prodotti...",
        "found_pages":      "{n} pagine trovate — apertura di {stores}...",
        "browsed":          "{store} navigato ({done}/{total})",
        "found_prods":      "{n} prodotti nel budget — calcolo punteggi...",
        "scoring":          "Valutazione con AI...",
        "mainstream_try":   "Nessun risultato negli store specializzati — provo i grandi rivenditori...",
        "global":           "Tentativo di ricerca globale...",
        "suggestions":      "Generazione di suggerimenti...",
        "results_header":   "Ecco i migliori prodotti classificati per punteggio di valore:",
        "fallback": (
            "Non ho trovato questo prodotto nei negozi locali — tutti i risultati erano "
            "esauriti o non soddisfacevano i tuoi criteri. "
            "Ecco le migliori opzioni trovate nei negozi globali:"
        ),
    },
    "es": {
        "intent":           "Clasificando la intención...",
        "researching":      "Investigando recomendaciones de la comunidad...",
        "cache":            "Comprobando la caché...",
        "search":           "Buscando productos...",
        "found_pages":      "{n} páginas encontradas — abriendo {stores}...",
        "browsed":          "{store} navegado ({done}/{total})",
        "found_prods":      "{n} productos dentro del presupuesto — calculando puntuaciones...",
        "scoring":          "Puntuación con IA...",
        "mainstream_try":   "Sin resultados en tiendas especializadas — probando grandes tiendas...",
        "global":           "Intentando búsqueda global...",
        "suggestions":      "Generando sugerencias...",
        "results_header":   "Aquí están los mejores productos clasificados por puntuación de valor:",
        "fallback": (
            "No encontré este producto en tiendas locales — todos los resultados estaban "
            "agotados o no cumplían tus criterios. "
            "Aquí están las mejores opciones de tiendas globales:"
        ),
    },
    "pl": {
        "intent":           "Klasyfikacja intencji...",
        "researching":      "Wyszukiwanie rekomendacji społeczności...",
        "cache":            "Sprawdzanie pamięci podręcznej...",
        "search":           "Szukam produktów...",
        "found_pages":      "Znaleziono {n} stron — otwieranie {stores}...",
        "browsed":          "Przeglądnięto {store} ({done}/{total})",
        "found_prods":      "Znaleziono {n} produktów w budżecie — obliczanie wyników...",
        "scoring":          "Ocenianie przez AI...",
        "mainstream_try":   "Nic w sklepach specjalistycznych — próba dużych sklepów...",
        "global":           "Próba globalnego wyszukiwania...",
        "suggestions":      "Generowanie sugestii...",
        "results_header":   "Oto najlepsze produkty według wyniku wartości:",
        "fallback": (
            "Nie znalazłem tego produktu w lokalnych sklepach — wszystkie wyniki były "
            "niedostępne lub nie spełniały Twoich kryteriów. "
            "Oto najlepsze opcje znalezione w sklepach globalnych:"
        ),
    },
    "nl": {
        "intent":           "Intentie wordt geclassificeerd...",
        "researching":      "Community-aanbevelingen worden onderzocht...",
        "cache":            "Cache wordt gecontroleerd...",
        "search":           "Producten worden gezocht...",
        "found_pages":      "{n} pagina's gevonden — {stores} wordt geopend...",
        "browsed":          "{store} doorzocht ({done}/{total})",
        "found_prods":      "{n} producten binnen budget — scores worden berekend...",
        "scoring":          "AI-scoring...",
        "mainstream_try":   "Niets bij gespecialiseerde winkels — grote retailers worden geprobeerd...",
        "global":           "Wereldwijde zoekopdracht proberen...",
        "suggestions":      "Suggesties worden gegenereerd...",
        "results_header":   "Hier zijn de beste producten gerangschikt op waardepunt:",
        "fallback": (
            "Ik kon dit product niet vinden bij lokale retailers — alle resultaten waren "
            "uitverkocht of voldeden niet aan uw criteria. "
            "Hier zijn de beste opties uit wereldwijde winkels:"
        ),
    },
    "pt": {
        "intent":           "Classificando a intenção...",
        "researching":      "Pesquisando recomendações da comunidade...",
        "cache":            "Verificando o cache...",
        "search":           "Pesquisando produtos...",
        "found_pages":      "{n} páginas encontradas — abrindo {stores}...",
        "browsed":          "{store} navegado ({done}/{total})",
        "found_prods":      "{n} produtos dentro do orçamento — calculando pontuações...",
        "scoring":          "Pontuação com IA...",
        "mainstream_try":   "Nada em lojas especializadas — tentando grandes varejistas...",
        "global":           "Tentando pesquisa global...",
        "suggestions":      "Gerando sugestões...",
        "results_header":   "Aqui estão os melhores produtos classificados por pontuação de valor:",
        "fallback": (
            "Não encontrei este produto em lojas locais — todos os resultados estavam "
            "esgotados ou não atendiam aos seus critérios. "
            "Aqui estão as melhores opções encontradas em lojas globais:"
        ),
    },
}


def _country_to_language(country: str) -> str:
    """Map a Supabase country field (name or ISO code) → language name."""
    return _COUNTRY_LANGUAGE.get(country.strip().lower(), "English")


_LANGUAGE_TO_ISO: dict[str, str] = {name: code for code, name in _ISO_TO_LANGUAGE.items()}


def _t(lang: str, key: str, **kwargs) -> str:
    """
    Translate a status message key, falling back to English.
    `lang` is a language NAME ("Romanian", as used everywhere in the pipeline and
    passed to Gemini) or an ISO 639-1 code ("ro"). _STATUS_I18N is keyed by code,
    so names are converted first. Looking names up directly always fell through
    to English.
    """
    code = _LANGUAGE_TO_ISO.get(lang, lang)
    bucket = _STATUS_I18N.get(code) or _STATUS_I18N["en"]
    template = bucket.get(key) or _STATUS_I18N["en"].get(key, key)
    return template.format(**kwargs) if kwargs else template


_OUT_OF_STOCK_SIGNALS = frozenset({
    # English
    "outofstock", "out of stock", "out-of-stock",
    "sold out", "unavailable", "currently unavailable", "no longer available",
    "temporarily out of stock",
    # Romanian
    "indisponibil", "stoc epuizat", "stoc 0",
    # French
    "rupture de stock", "indisponible", "en rupture",
    # German
    "nicht verfügbar", "nicht vorrätig", "ausverkauft", "vergriffen",
    # Spanish
    "agotado", "no disponible", "sin stock",
    # Italian
    "esaurito", "non disponibile", "non disponible",
    # Polish
    "niedostępny", "brak w magazynie", "brak towaru", "wyprzedany",
    # Dutch (NL/BE)
    "niet op voorraad", "uitverkocht", "niet beschikbaar",
    # Portuguese (PT/BR)
    "esgotado", "indisponível", "sem stock", "fora de estoque",
    # Swedish
    "slut i lager", "tillfälligt slut", "ej i lager",
    # Norwegian
    "ikke på lager", "utsolgt",
    # Danish
    "udsolgt",
    # Finnish
    "ei varastossa", "loppunut",
    # Czech / Slovak
    "není skladem", "nedostupné", "vyprodáno", "nie je na sklade",
    # Hungarian
    "elfogyott", "nem elérhető", "nincs készleten",
    # Greek
    "μη διαθέσιμο", "εξαντλήθηκε",
    # Turkish
    "stokta yok", "tükendi",
    # Russian
    "нет в наличии", "нет на складе",
    # Japanese
    "在庫切れ", "品切れ",
    # Korean
    "품절",
    # Chinese (simplified)
    "缺货", "无货",
})


def _pick_contenders(
    scraped: list[dict],
    budget_max: float | None,
    n: int = 10,
    excluded_keywords: list[str] | None = None,
    price_floor: float | None = None,
) -> list[dict]:
    """
    Drop out-of-stock, over-budget, wrong-category, and below-floor-price pages,
    then return the top `n` ranked by data richness before the Gemini scoring call.

    excluded_keywords — lowercase terms that must not appear in title, category, or
    breadcrumb; populated by Gemini when the user complains of wrong-category results.
    price_floor — minimum plausible price for the real product; eliminates accessories
    and toys that slip through under the category keyword.
    """
    kw_lower = [k.lower() for k in (excluded_keywords or [])]

    def _available(s: dict) -> bool:
        avail = ((s.get("jsonld") or {}).get("availability") or "").lower()
        if avail and any(sig in avail for sig in _OUT_OF_STOCK_SIGNALS):
            return False
        md_head = (s.get("markdown") or "")[:1500].lower()
        return not any(sig in md_head for sig in _OUT_OF_STOCK_SIGNALS)

    def _single_product(s: dict) -> bool:
        """Reject listing pages and marketing/blog pages (see services/page_type.py)."""
        return (s.get("jsonld") or {}).get("page_type") not in ("listing", "other")

    def _in_budget(s: dict) -> bool:
        if not budget_max:
            return True
        price = (s.get("jsonld") or {}).get("price")
        if price is None:
            return True  # unknown price — keep, Gemini will judge
        try:
            return float(str(price).replace(",", ".")) <= budget_max * 1.15
        except (TypeError, ValueError):
            return True

    def _above_floor(s: dict, floor: float | None) -> bool:
        """Drop products priced below the minimum realistic floor (accessories / toys)."""
        if not floor:
            return True
        price = (s.get("jsonld") or {}).get("price")
        if price is None:
            return True  # price unknown — keep; Gemini will score appropriately
        try:
            return float(str(price).replace(",", ".")) >= floor
        except (TypeError, ValueError):
            return True

    def _right_category(s: dict) -> bool:
        """
        Reject pages whose title, JSON-LD category, or breadcrumb contain any of the
        excluded keywords. Cosine similarity is blind to 'NOT' — this is the hard filter
        that stops accessories from polluting a real-product search.
        """
        if not kw_lower:
            return True
        jld = s.get("jsonld") or {}
        # Aggregate all category-related text from JSON-LD + title
        haystack = " ".join(filter(None, [
            (jld.get("category") or ""),
            (jld.get("breadcrumb") or ""),
            (s.get("title") or ""),
            # first 200 chars of markdown often contains the category path
            (s.get("markdown") or "")[:200],
        ])).lower()
        return not any(kw in haystack for kw in kw_lower)

    def _richness(s: dict) -> int:
        score = len(s.get("markdown") or "")
        jld = s.get("jsonld") or {}
        if jld.get("price"):   score += 5_000
        if jld.get("rating"):  score += 2_000
        if jld.get("name"):    score += 1_000
        return score

    def _select(floor: float | None) -> list[dict]:
        return [
            s for s in scraped
            if (
                (len(s.get("markdown") or "") > 200 or s.get("_catalog"))
                and _single_product(s)
                and _available(s)
                and _in_budget(s)
                and _above_floor(s, floor)
                and _right_category(s)
            )
        ]

    candidates = _select(price_floor)
    if price_floor and len(candidates) < _RESULTS_SHOWN:
        # The floor is the intent model's guess. When it leaves too few products,
        # halve it instead of showing one or two results.
        relaxed = _select(price_floor * 0.5)
        if len(relaxed) > len(candidates):
            logger.info("[CONTENDER] price floor %.0f left %d product(s); relaxed to %.0f → %d",
                        price_floor, len(candidates), price_floor * 0.5, len(relaxed))
            candidates = relaxed
    dropped = len(scraped) - len(candidates)
    if dropped:
        logger.info(
            "[CONTENDER] dropped %d/%d pages (wrong category or below price floor)",
            dropped, len(scraped),
        )
    candidates.sort(key=_richness, reverse=True)
    return candidates[:n]


_RESULTS_SHOWN = 3      # products shown to the user
_SANITY_SPARES = 5      # extra scored candidates that can replace rejected picks
_SPECIALTY_TOLERANCE = 10.0   # a specialty-shop product may take the last slot if within this many points
_MAINSTREAM_MAX_URLS = 18     # pages downloaded from big shops per search (bounds proxy traffic)
_EXPAND_PER_LISTING = 3
_EXPAND_TOTAL = 8


def _listing_expansion_urls(scraped: list[dict], exclude: set[str]) -> list[str]:
    """Product links found on scraped listing pages, capped per page and in total."""
    out: list[str] = []
    for s in scraped:
        jld = s.get("jsonld") or {}
        if jld.get("page_type") != "listing":
            continue
        taken = 0
        for link in jld.get("listing_links") or []:
            if link in exclude or link in out:
                continue
            out.append(link)
            taken += 1
            if taken >= _EXPAND_PER_LISTING or len(out) >= _EXPAND_TOTAL:
                break
        if len(out) >= _EXPAND_TOTAL:
            break
    return out


def _build_search_query(
    localized_query: str | None,
    params: IntentParams,
    local_domains: list[str] | None,
) -> tuple[str, list[str] | None]:
    """
    Return the Tavily search query and domain list.

    Uses Gemini's localized_search_query as the base (correct e-commerce terminology,
    no budget injection). Appends "buy" as a Python-level commercial intent signal so
    Google's index surfaces product listing pages instead of manufacturer brand pages
    with high domain authority but no checkout.
    Falls back to preference + category if Gemini produced no query.
    """
    base = localized_query.strip() if localized_query else (
        " ".join(filter(None, [params.preference, params.category])) or "product"
    )
    return f"{base} buy", local_domains or None


# Pipeline Helper

async def _run_product_pipeline(
    query: str,
    params: IntentParams,
    city: str,
    country: str,
    local_domains: list[str] | None,
    excluded_urls: set[str] | None = None,
    is_global: bool = False,
    on_event=None,
    user_language: str = "English",
    excluded_keywords: list[str] | None = None,
    price_floor: float | None = None,
    community_picks: list[str] | None = None,
    specific_models: list[str] | None = None,
    no_global_supplement: bool = False,
    shop_categories: frozenset[str] | None = None,
) -> list[dict]:
    """One pass over one set of shops: collect pages, then rank them."""
    scraped = await _collect_pages(
        query, params, local_domains, excluded_urls,
        is_global=is_global, on_event=on_event, user_language=user_language,
        specific_models=specific_models, no_global_supplement=no_global_supplement,
        shop_categories=shop_categories,
    )
    return await _rank_pages(
        scraped, params, city, country,
        is_global=is_global, on_event=on_event, user_language=user_language,
        excluded_keywords=excluded_keywords, price_floor=price_floor,
        community_picks=community_picks,
    )


async def _collect_pages(
    query: str,
    params: IntentParams,
    local_domains: list[str] | None,
    excluded_urls: set[str] | None = None,
    is_global: bool = False,
    on_event=None,
    user_language: str = "English",
    specific_models: list[str] | None = None,
    no_global_supplement: bool = False,
    shop_categories: frozenset[str] | None = None,
    max_urls: int | None = None,
) -> list[dict]:
    """
    Phases 1-2 of a pass: find product pages and download them.

    Phase 1 — Tavily: search the given shops (once per model name when
              `specific_models` is set), then drop category/listing URLs.
    Phase 2 — Scrape every URL in parallel; listing pages are followed one level.

    max_urls caps how many URLs are downloaded, which bounds proxy traffic.
    Returns the scraped page records (not yet filtered or scored), or [].
    """
    # ── Phase 1: Tavily radar ──────────────────────────────────────────────
    if on_event:
        await on_event({"type": "status", "message": _t(user_language, "search")})

    tavily_results: list[dict] = []

    if specific_models:
        # Per-model queries yield PDPs directly; broad category queries return listing/search pages.
        # Each model search targets the local domains (or global when local_domains is None).
        seen_pdp: set[str] = set()
        for model in specific_models[:3]:
            model_hits = await run_in_threadpool(
                tavily_service.search_products, f"{model} buy", 8, local_domains
            )
            for r in model_hits:
                if r["url"] not in seen_pdp:
                    tavily_results.append(r)
                    seen_pdp.add(r["url"])
        logger.info("[P1/TAVILY] specific_models (%d): %d results", len(specific_models), len(tavily_results))
    elif local_domains:
        tavily_results = await run_in_threadpool(
            tavily_service.search_products, query, 20, local_domains
        )
        logger.info("[P1/TAVILY] local (%s): %d results", ", ".join(local_domains), len(tavily_results))

    if len(tavily_results) == 0 and not is_global and not no_global_supplement:
        # Supplement with global e-commerce domains when local/model searches come up empty.
        # Skipped for is_global=True runs and for the niche-first pass (no_global_supplement=True)
        # so the caller can try mainstream country domains before jumping straight to global.
        supplement_domains = retailers_service.get_global_domains(shop_categories) or None
        if specific_models:
            seen_pdp = {r["url"] for r in tavily_results}
            for model in specific_models[:3]:
                model_hits = await run_in_threadpool(
                    tavily_service.search_products, f"{model} buy", 8, supplement_domains
                )
                for r in model_hits:
                    if r["url"] not in seen_pdp:
                        tavily_results.append(r)
                        seen_pdp.add(r["url"])
            logger.info("[P1/TAVILY] specific_models global supplement: %d results", len(tavily_results))
        else:
            global_results = await run_in_threadpool(
                tavily_service.search_products, query, 15, supplement_domains
            )
            logger.info("[P1/TAVILY] global supplement: %d results", len(global_results))
            seen = {r["url"] for r in tavily_results}
            for r in global_results:
                if r["url"] not in seen:
                    tavily_results.append(r)
                    seen.add(r["url"])

    if excluded_urls:
        before_excl = len(tavily_results)
        tavily_results = [r for r in tavily_results if r["url"] not in excluded_urls]
        dropped = before_excl - len(tavily_results)
        if dropped:
            logger.info("[P1/TAVILY] dropped %d excluded URL(s)", dropped)

    # Drop category/listing/search URLs — only scrape product detail pages
    before_shape = len(tavily_results)
    tavily_results = [r for r in tavily_results if is_likely_product_url(r["url"])]
    dropped_cat = before_shape - len(tavily_results)
    if dropped_cat:
        logger.info("[P1/TAVILY] dropped %d category/listing URLs via shape filter", dropped_cat)

    logger.info("[P1/TAVILY] %d total URLs for fast filter", len(tavily_results))
    if not tavily_results:
        logger.warning("[P1/TAVILY] no URLs passed filters — returning empty")
        return []

    if max_urls and len(tavily_results) > max_urls:
        logger.info("[P1/TAVILY] capping %d URLs to %d", len(tavily_results), max_urls)
        tavily_results = tavily_results[:max_urls]

    url_to_title = {r["url"]: r.get("title", "") for r in tavily_results}

    # ── Phase 2: curl_cffi scrape ─────────────────────────────────────────
    urls = [r["url"] for r in tavily_results]

    if on_event:
        unique_domains = list(dict.fromkeys(
            urlparse(u).netloc.removeprefix("www.") for u in urls
        ))
        stores_str = ", ".join(_store_name(d) for d in unique_domains)
        await on_event({
            "type": "status",
            "message": _t(user_language, "found_pages", n=len(urls), s="s" if len(urls) != 1 else "", stores=stores_str),
        })

    # Per-URL callback: fires as each scrape resolves (parallel, out-of-order)
    async def _on_url_done(url: str, done: int, total: int) -> None:
        if on_event:
            domain = urlparse(url).netloc.removeprefix("www.") or url
            await on_event({
                "type": "status",
                "message": _t(user_language, "browsed",
                              store=_store_name(domain), done=done, total=total),
            })

    scraped: list[dict] = await scraper_service.scrape_urls(
        urls, on_done=_on_url_done if on_event else None
    )
    for s in scraped:
        s["title"] = url_to_title.get(s["url"], "")

    # A search hit that turned out to be a category page is not wasted: follow
    # the product links found on it (one level only) and scrape those instead.
    extra_urls = _listing_expansion_urls(scraped, exclude=set(urls) | (excluded_urls or set()))
    if extra_urls:
        logger.info("[P2/EXPAND] following %d product link(s) from listing pages", len(extra_urls))
        scraped.extend(await scraper_service.scrape_urls(extra_urls))

    return scraped


def _reserve_specialty_slot(
    approved: list[dict],
    niche_domains: set[str],
    shown: int = _RESULTS_SHOWN,
    tolerance: float = _SPECIALTY_TOLERANCE,
) -> list[dict]:
    """
    Choose the `shown` products to display, keeping a slot for a specialty shop.

    `approved` holds every product the double-check accepted, best first. If none of
    the top `shown` comes from a specialty shop, the best specialty product replaces
    the last one, but only when its score is within `tolerance` points of it.
    """
    top = approved[:shown]
    if not niche_domains or len(approved) <= shown:
        return top

    def _is_niche(p: dict) -> bool:
        host = (urlparse(p.get("url", "")).hostname or "").removeprefix("www.")
        return host in niche_domains or any(host.endswith("." + d) for d in niche_domains)

    if any(_is_niche(p) for p in top):
        return top
    best_niche = next((p for p in approved[shown:] if _is_niche(p)), None)
    if best_niche and top and top[-1]["value_score"] - best_niche["value_score"] <= tolerance:
        return top[:-1] + [best_niche]
    return top


async def _rank_pages(
    scraped: list[dict],
    params: IntentParams,
    city: str,
    country: str,
    is_global: bool = False,
    on_event=None,
    user_language: str = "English",
    excluded_keywords: list[str] | None = None,
    price_floor: float | None = None,
    community_picks: list[str] | None = None,
    niche_domains: set[str] | None = None,
) -> list[dict]:
    """
    Phases 3-5: filter the downloaded pages, score them and double-check the picks.

    Contender filter, rule-based scoring (top 8), OpenAI product-type check (rejected
    picks are replaced by the next best), then the top 3 with a slot kept for a
    specialty shop when `niche_domains` is given. Returns [] when nothing survives.
    """
    contenders = _pick_contenders(
        scraped, params.budget_max,
        excluded_keywords=excluded_keywords,
        price_floor=price_floor,
    )
    logger.info(
        "[P2/SCRAPER] %d/%d URLs passed contender filter",
        len(contenders), len(scraped),
    )
    for c in contenders:
        logger.info("  ↳ %s  (%d chars, price=%s)",
                    c["url"], len(c.get("markdown", "")),
                    (c.get("jsonld") or {}).get("price", "?"))

    if not contenders:
        logger.warning("[P2/SCRAPER] no contenders after filter — returning empty")
        return []

    if on_event:
        n = len(contenders)
        await on_event({
            "type": "status",
            "message": _t(user_language, "found_prods", n=n, s="s" if n != 1 else ""),
        })

    # ── Phase 3: rule-based scoring (no LLM call) ─────────────────────────
    if on_event:
        await on_event({"type": "status", "message": _t(user_language, "scoring")})

    search_description = (
        f"{params.preference} {params.category}"
        + (f" under {params.budget}" if params.budget else "")
    )
    ranked = await run_in_threadpool(
        scoring_service.score_and_rank_products,
        contenders,
        search_description,
        params.budget_max,
        params.budget_currency,
        city,
        country,
        is_global,
        user_language,
        community_picks or [],
        limit=_RESULTS_SHOWN + _SANITY_SPARES,
    )
    logger.info("[P3/SCORING] returned %d ranked products", len(ranked))

    # ── Phase 4: OpenAI sanity check ──────────────────────────────────────
    # A second model verifies each pick is the right product type (e.g. user
    # asked for headphones, result is a headset or earbuds). Rejected picks are
    # replaced by the next best approved ones from the spare candidates, so the
    # user still gets up to _RESULTS_SHOWN products. Fails open when OpenAI is
    # unavailable.
    if ranked:
        ranked = await run_in_threadpool(
            openai_router.sanity_check_products,
            ranked,
            params.category or "",
            params.preference or None,
        )
        if not ranked:
            logger.warning("[P5/SANITY] all products denied — treating as no results")
        else:
            ranked = _reserve_specialty_slot(ranked, niche_domains or set())
            for n, p in enumerate(ranked, 1):
                p["rank"] = n

    return ranked


_SERPAPI_LANGUAGE = {"ro": "ro", "de": "de", "fr": "fr", "it": "it", "es": "es", "pl": "pl", "hu": "hu"}
_UNVERIFIED_NOTE = {
    "ro": " Prețul vine de la Google Shopping; pagina magazinului nu a putut fi verificată acum.",
    "en": " Price from Google Shopping; the shop page could not be checked just now.",
}
_MAX_STALE_RECHECKS = 12   # shop pages re-downloaded while a user waits


def _catalog_enabled(country_code: str, search_globally: bool) -> bool:
    """The catalog flow needs a SerpApi key, a known country and a country-scoped search."""
    if settings.data_source.strip().lower() == "scraper":
        return False
    return bool(country_code) and not search_globally and serpapi_service.is_configured()


async def _rank_catalog_items(
    items: list[dict], params: IntentParams, city: str, country: str,
    excluded_urls: set[str] | None, **rank_kwargs,
) -> list[dict]:
    """Turn catalog offers into records, rank them like scraped pages, and say so in
    the answer when a price could not be checked on the shop's page."""
    items = [it for it in items if it["offer"]["url"] not in (excluded_urls or set())]
    records = [catalog_service.item_to_record(it) for it in items]
    if not records:
        return []
    ranked = await _rank_pages(records, params, city, country, **rank_kwargs)
    unverified = {r["url"] for r in records if r.get("_unverified")}
    note = _UNVERIFIED_NOTE.get(_LANGUAGE_TO_ISO.get(rank_kwargs.get("user_language", "English"), "en"),
                                _UNVERIFIED_NOTE["en"])
    for p in ranked:
        if p.get("url") in unverified:
            p["reasoning"] = (p.get("reasoning") or "").rstrip() + note
    offer_ids = [r["_offer_id"] for r in records if r["url"] in {p.get("url") for p in ranked}]
    await run_in_threadpool(catalog_service.mark_shown, offer_ids)
    return ranked


async def _run_catalog_flow(
    query_text: str, params: IntentParams, city: str, country: str, country_code: str,
    embedding: list[float] | None, excluded_urls: set[str] | None, on_event=None,
    user_language: str = "English", excluded_keywords: list[str] | None = None,
    price_floor: float | None = None, community_picks: list[str] | None = None,
) -> list[dict]:
    """
    Catalog-first search.

      known query → read its products from the catalog, re-check stale shop pages
                    with the scraper (no SerpApi call), rank
      new query   → 1 SerpApi search + product lookups for direct shop links, scrape
                    those pages, save everything to the catalog, rank

    Returns [] when the catalog can't answer (SerpApi unavailable or nothing valid), so
    the caller can fall back to the scraper pipeline.
    """
    key = catalog_service.normalize_query(query_text)
    if not key:
        return []
    rank_kwargs = dict(
        is_global=False, on_event=on_event, user_language=user_language,
        excluded_keywords=excluded_keywords, price_floor=price_floor,
        community_picks=community_picks,
    )

    # ── Known query: no SerpApi call ────────────────────────────────────
    known = await run_in_threadpool(
        catalog_service.find_query, key, embedding, country, settings.catalog_query_max_age_hours
    )
    if known:
        items = await run_in_threadpool(catalog_service.get_catalog_items, known["product_ids"])
        stale = catalog_service.stale_items(items, settings.catalog_stale_after_hours)[:_MAX_STALE_RECHECKS]
        if stale:
            logger.info("[CATALOG] known query %r: re-checking %d stale offer(s)", key, len(stale))
            await catalog_pipeline.refresh_items(stale, use_cache=False)
            items = await run_in_threadpool(catalog_service.get_catalog_items, known["product_ids"])
        ranked = await _rank_catalog_items(items, params, city, country, excluded_urls, **rank_kwargs)
        if ranked:
            await run_in_threadpool(catalog_service.touch_query, known["id"])
            return ranked
        logger.info("[CATALOG] known query %r gave no valid product; trying discovery", key)

    # ── New query: SerpApi discovery ────────────────────────────────────
    allowed = set(retailers_service.get_domains_for_country(country_code, frozenset()) or [])
    allowed |= set(retailers_service.get_global_domains(frozenset()) or [])
    found = await catalog_pipeline.discover(
        query_text, country_code, _SERPAPI_LANGUAGE.get(country_code.lower(), "en"),
        allowed, params.budget_max, params.budget_currency,
    )
    if not found:
        return []
    product_ids = await run_in_threadpool(catalog_service.save_discovery, key, country, embedding, found)
    if not product_ids:
        return []
    items = await run_in_threadpool(catalog_service.get_catalog_items, product_ids)
    await catalog_pipeline.verify_items(items)
    items = await run_in_threadpool(catalog_service.get_catalog_items, product_ids)
    return await _rank_catalog_items(items, params, city, country, excluded_urls, **rank_kwargs)


async def _run_parallel_passes(
    query: str,
    params: IntentParams,
    city: str,
    country: str,
    *,
    niche: list[str] | None,
    mainstream: list[str] | None,
    run_mainstream: bool,
    excluded_urls: set[str] | None = None,
    on_event=None,
    user_language: str = "English",
    excluded_keywords: list[str] | None = None,
    price_floor: float | None = None,
    community_picks: list[str] | None = None,
    specific_models: list[str] | None = None,
    shop_categories: frozenset[str] | None = None,
) -> list[dict]:
    """
    Search specialty (niche) shops and local mainstream shops at the same time,
    merge every downloaded page, then filter, score and double-check once.

    The mainstream side is capped at _MAINSTREAM_MAX_URLS pages to bound proxy
    traffic. A side that fails or finds nothing does not stop the other one.
    """
    common = dict(
        excluded_urls=excluded_urls, is_global=False, on_event=on_event,
        user_language=user_language, specific_models=specific_models,
        no_global_supplement=True, shop_categories=shop_categories,
    )
    jobs: list = []
    if niche:
        jobs.append(_collect_pages(query, params, niche, **common))
    if run_mainstream:
        jobs.append(_collect_pages(query, params, mainstream, max_urls=_MAINSTREAM_MAX_URLS, **common))
    if not jobs:
        return []

    outcomes = await asyncio.gather(*jobs, return_exceptions=True)
    merged: list[dict] = []
    seen: set[str] = set()
    for outcome in outcomes:
        if isinstance(outcome, BaseException):
            logger.warning("[PARALLEL] one side failed: %r", outcome)
            continue
        for page in outcome:
            if page.get("url") not in seen:
                seen.add(page.get("url"))
                merged.append(page)
    logger.info(
        "[PARALLEL] niche=%s mainstream=%s → %d pages merged",
        len(niche or []), len(mainstream or []) if run_mainstream else "off", len(merged),
    )
    if not merged:
        return []

    return await _rank_pages(
        merged, params, city, country,
        is_global=False, on_event=on_event, user_language=user_language,
        excluded_keywords=excluded_keywords, price_floor=price_floor,
        community_picks=community_picks, niche_domains=set(niche or []),
    )


# Sync helpers (called via run_in_threadpool or asyncio.create_task)

def _save_chat_history(
    user_id: str,
    prompt: str,
    image_included: bool,
    intent: str,
    response_data: dict,
) -> None:
    """Persist chat turn to Supabase — runs in a thread pool, fire-and-forget."""
    supabase = get_supabase_admin()
    try:
        supabase.table("chat_history").insert(
            {
                "user_id": user_id,
                "prompt": prompt,
                "image_included": image_included,
                "intent": intent,
                "response_json": response_data,
            }
        ).execute()
    except Exception as exc:
        logger.warning("chat_history write failed: %s", exc)


# Endpoints

@router.post("/admin/clear-cache")
async def clear_cache(current_user: dict = Depends(require_admin)):
    """Wipe all caches: Supabase search_cache + scrape_cache and the in-memory shop policy cache."""
    summary = await run_in_threadpool(cache_service.clear_all_caches)
    return {"cleared": True, "summary": summary}


@router.get("/history")
async def get_history(current_user: dict = Depends(get_current_user)):
    """Return the last 50 chat turns for the authenticated user, newest first."""
    user_id = current_user["user_id"]
    supabase = get_supabase_admin()
    try:
        result = (
            supabase.table("chat_history")
            .select("id, prompt, intent, response_json, image_included, created_at")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(50)
            .execute()
        )
        return {"entries": result.data or []}
    except Exception as exc:
        logger.warning("chat_history fetch failed: %s", exc)
        raise HTTPException(status_code=503, detail="Could not load history")


@router.post("/chat")
async def chat(
    req: ChatRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    Streaming SSE endpoint — emits newline-delimited JSON events:

      data: {"type": "status", "message": "Searching for products..."}\n\n
      data: {"type": "status", "message": "Reading 8 product pages..."}\n\n
      data: {"type": "result", "data": { ...ChatResponse... }}\n\n

    Or on error:
      data: {"type": "error", "message": "..."}\n\n

    The frontend reads the stream with fetch() + ReadableStream and renders
    progress messages until the final "result" event arrives.  This avoids
    Vercel's 20-second serverless function timeout because the long-running
    work happens on the Railway backend — the browser connection stays open
    for as long as necessary.
    """
    if not req.messages:
        raise HTTPException(status_code=422, detail="messages array cannot be empty")

    user_id = current_user["user_id"]
    last_message = req.messages[-1]
    image_included = bool(last_message.image_base64)

    # Fetch profile before starting the stream — blocking I/O, done once.
    supabase = get_supabase_admin()
    profile_result = (
        supabase.table("profiles")
        .select("city, country")
        .eq("id", user_id)
        .single()
        .execute()
    )
    profile = profile_result.data or {}
    city: str = profile.get("city") or ""
    country: str = profile.get("country") or ""

    # Queue bridges the pipeline coroutine and the SSE generator.
    event_q: asyncio.Queue[dict] = asyncio.Queue()

    async def emit(event: dict) -> None:
        await event_q.put(event)

    async def run_pipeline() -> None:
        try:
            # ── 1. Intent classification (OpenAI gpt-4o-mini front-end router) ─
            # gpt-4o-mini classifies intent, extracts budget and builds the localized
            # query. Falls back to Gemini classify_intent if OpenAI is unavailable.
            # Country guesses the language for the first status message.
            default_language = _country_to_language(country) if country else "English"
            await emit({"type": "status", "message": _t(default_language, "intent")})
            intent_data = await run_in_threadpool(
                openai_router.classify_intent_and_route, req.messages, city, country
            )

            # Detect user language from Gemini's response; fall back to country guess.
            lang_code: str = intent_data.get("language_code") or ""
            detected_language: str = _ISO_TO_LANGUAGE.get(lang_code, default_language)

            intent: str = intent_data.get("intent", "CHAT")
            reply: str | None = intent_data.get("reply")
            raw_params: dict = intent_data.get("collected_params") or {}
            search_globally: bool = bool(intent_data.get("search_globally", False))
            is_refinement: bool = bool(intent_data.get("is_refinement", False))
            # Hybrid-search hard filters — populated by Gemini on wrong-category complaints.
            # These break the cosine-similarity blind spot for negations ("NOT accessories").
            excluded_keywords: list[str] = intent_data.get("excluded_keywords") or []
            price_floor: float | None = intent_data.get("price_floor") or None
            specific_models: list[str] | None = intent_data.get("specific_models") or None
            # Which types of shop sell this product — restricts every domain lookup
            # below. Empty set = unknown category → no filtering.
            shop_categories = retailers_service.normalize_categories(
                intent_data.get("shop_categories")
            )
            gemini_domains: list[str] | None = (
                None if search_globally else (intent_data.get("local_domains") or None)
            )
            gemini_localized_query: str | None = (
                intent_data.get("localized_search_query")
                or intent_data.get("search_query")
                or None
            )

            collected_params = IntentParams(
                category=raw_params.get("category"),
                budget=raw_params.get("budget"),
                budget_max=raw_params.get("budget_max"),
                budget_currency=raw_params.get("budget_currency"),
                preference=raw_params.get("preference"),
            )

            # ── 2. CHAT / CLARIFY — return immediately ───────────────────────
            if intent in ("CHAT", "CLARIFY"):
                response = ChatResponse(
                    intent=intent,
                    reply=reply or "How can I help you find the perfect product?",
                    collected_params=collected_params,
                )
                asyncio.create_task(run_in_threadpool(
                    _save_chat_history,
                    user_id, last_message.content, image_included,
                    intent, response.model_dump(),
                ))
                await emit({"type": "result", "data": response.model_dump()})
                return

            # ── 3. Build query + domain resolution ──────────────────────────
            excluded_urls: set[str] = set(req.excluded_urls) if req.excluded_urls else set()

            # Domain resolution: DB is authoritative, Gemini's hint is fallback.
            # supported_retailers table maps ISO country codes → active domains +
            # proxy requirements, so we never need to hardcode retailer lists.
            # niche_domains = mid-market/specialty tier (searched first — better
            # scrapability and JSON-LD than mainstream platforms like Amazon/eMag).
            country_code = retailers_service.country_name_to_iso(country) if country else ""
            if search_globally:
                niche_domains: list[str] | None = None
                local_domains = None
            elif not country_code:
                # Unknown country — use Gemini's domain hint; no niche split available
                niche_domains = None
                local_domains = gemini_domains or None
            else:
                db_domains = retailers_service.get_domains_for_country(
                    country_code, shop_categories
                )
                niche_domains = retailers_service.get_niche_domains_for_country(
                    country_code, shop_categories
                ) or None
                local_domains = db_domains or gemini_domains or None

            deterministic_query, local_domains = _build_search_query(
                gemini_localized_query, collected_params, local_domains
            )
            logger.info(
                "[SEARCH] query=%r  country_code=%r  categories=%s  niche=%d  all=%d  "
                "city=%r  country=%r  excluded=%d  global=%s  refinement=%s",
                deterministic_query, country_code, sorted(shop_categories) or "any",
                len(niche_domains or []), len(local_domains or []),
                city, country, len(excluded_urls), search_globally, is_refinement,
            )

            await emit({"type": "status", "message": _t(detected_language, "cache")})
            embedding: list[float] = await run_in_threadpool(
                gemini_service.generate_embedding, deterministic_query
            )
            cached = None
            if not excluded_urls and not is_refinement and embedding:
                cached = await run_in_threadpool(
                    cache_service.lookup_cache,
                    embedding,
                    collected_params.category or "",
                    collected_params.budget_max,
                    collected_params.budget_currency,
                    country,
                )

            if cached:
                products = [Product(**p) for p in cached]
                response = ChatResponse(
                    intent="SEARCH",
                    reply=_t(detected_language, "results_header"),
                    products=products,
                    collected_params=collected_params,
                    from_cache=True,
                )
                asyncio.create_task(run_in_threadpool(
                    _save_chat_history,
                    user_id, last_message.content, image_included,
                    "SEARCH", response.model_dump(),
                ))
                await emit({"type": "result", "data": response.model_dump()})
                return

            # ── 4. Community research phase ─────────────────────────────────
            # Runs before Tavily on every cache miss. Gemini uses Google Search
            # grounding to find Reddit/Twitter/forum consensus, then:
            #   • streams the insight to the frontend (masks Tavily latency)
            #   • passes picks to the scorer as a soft quality_confidence signal
            # NOTE: picks are NOT injected into the Tavily query — they are
            # guidance only. Injecting model names would constrain Tavily to those
            # exact (often expensive/out-of-budget) products and return zero results.
            community_picks: list[str] = []
            await emit({"type": "status", "message": _t(detected_language, "researching")})
            try:
                research = await asyncio.wait_for(
                    run_in_threadpool(
                        gemini_service.research_community_picks,
                        collected_params.category or "",
                        collected_params.preference or None,
                        collected_params.budget or None,
                        detected_language,
                    ),
                    timeout=15.0,
                )
                community_picks = research.get("recommendations") or []
                if research.get("insight"):
                    await emit({"type": "status", "message": research["insight"]})
            except Exception as _research_exc:
                logger.warning("[RESEARCH] phase failed, continuing without: %s", _research_exc)

            # ── 5. Specialty + local mainstream shops, searched in parallel ──
            # Specialty (niche) shops have lighter anti-bot measures and richer
            # JSON-LD; mainstream shops have far more stock. Both are searched
            # at the same time and ranked together, so one thin side no longer
            # leaves the user with one or two results.
            global_niche = retailers_service.get_global_niche_domains(shop_categories)
            if search_globally:
                combined_niche: list[str] | None = global_niche or None
            else:
                combined_niche = list(dict.fromkeys(
                    (niche_domains or []) + global_niche
                )) or None
            niche_set = set(combined_niche or [])
            if search_globally:
                run_mainstream, local_mainstream = False, None
            else:
                local_mainstream = [d for d in (local_domains or []) if d not in niche_set]
                if local_mainstream:
                    run_mainstream = True
                elif not combined_niche:
                    # No specialty shops known: search the local shops list as it is
                    # (None = no shop restriction, as before).
                    run_mainstream, local_mainstream = True, local_domains
                else:
                    run_mainstream = False

            ranked: list[dict] = []

            # Catalog first (SerpApi discovery for new queries, the catalog for known
            # ones). Anything that goes wrong here falls through to the scraper passes.
            if _catalog_enabled(country_code, search_globally):
                try:
                    ranked = await _run_catalog_flow(
                        gemini_localized_query or deterministic_query, collected_params,
                        city, country, country_code, embedding or None,
                        excluded_urls or None, on_event=emit, user_language=detected_language,
                        excluded_keywords=excluded_keywords or None, price_floor=price_floor,
                        community_picks=community_picks or None,
                    )
                except Exception as _catalog_exc:
                    logger.warning("[CATALOG] flow failed, using scraper pipeline: %s", _catalog_exc)
                    ranked = []
                if not ranked:
                    logger.info("[CATALOG] no result — falling back to the scraper pipeline")

            if not ranked:
                ranked = await _run_parallel_passes(
                    deterministic_query, collected_params, city, country,
                    niche=combined_niche,
                    mainstream=local_mainstream or None,
                    run_mainstream=run_mainstream,
                    excluded_urls=excluded_urls or None,
                    on_event=emit, user_language=detected_language,
                    excluded_keywords=excluded_keywords or None,
                    price_floor=price_floor,
                    community_picks=community_picks or None,
                    specific_models=specific_models,
                    shop_categories=shop_categories,
                )

            # ── 6. Global mainstream fallback ────────────────────────────────
            # Amazon, eBay, AliExpress, etc. — proxy-heavy, but last resort.
            # Only global mainstream domains are used here; niche ones were
            # already tried in 5a so there is no point re-querying them.
            fallback_message: str | None = None
            if not ranked and (local_domains or search_globally):
                logger.info("[SEARCH] niche+local scoring empty — retrying global mainstream")
                await emit({"type": "status", "message": _t(detected_language, "global")})
                global_mainstream = retailers_service.get_global_mainstream_domains(
                    shop_categories
                ) or None
                ranked = await _run_product_pipeline(
                    deterministic_query, collected_params, city, country, global_mainstream,
                    excluded_urls or None, is_global=True,
                    on_event=emit, user_language=detected_language,
                    excluded_keywords=excluded_keywords or None,
                    price_floor=price_floor,
                    community_picks=community_picks or None,
                    specific_models=specific_models,
                    shop_categories=shop_categories,
                )
                if ranked:
                    fallback_message = _t(detected_language, "fallback")

            # ── 7. No results path ───────────────────────────────────────────
            if not ranked:
                await emit({"type": "status", "message": _t(detected_language, "suggestions")})
                clarify_reply = await run_in_threadpool(
                    gemini_service.explain_no_results,
                    collected_params.category or "product",
                    collected_params.preference or "",
                    collected_params.budget_max,
                    collected_params.budget_currency,
                    city,
                    country,
                    detected_language,
                )
                no_results_response = ChatResponse(
                    intent="CLARIFY",
                    reply=clarify_reply,
                    collected_params=collected_params,
                )
                asyncio.create_task(run_in_threadpool(
                    _save_chat_history,
                    user_id, last_message.content, image_included,
                    "CLARIFY", no_results_response.model_dump(),
                ))
                await emit({"type": "result", "data": no_results_response.model_dump()})
                return

            # ── 8. Build final response ──────────────────────────────────────
            products: list[Product] = []
            for p in ranked:
                s = p.get("scores") or {}
                products.append(
                    Product(
                        rank=p.get("rank", len(products) + 1),
                        title=p.get("title", ""),
                        url=p.get("url", ""),
                        price=p.get("price"),
                        currency=p.get("currency"),
                        image_url=p.get("image_url"),
                        scores=ProductScores(
                            cost_efficiency=float(s.get("cost_efficiency", 0)),
                            quality_confidence=float(s.get("quality_confidence", 0)),
                            logistics=float(s.get("logistics", 0)),
                            trust=float(s.get("trust", 0)),
                        ),
                        value_score=float(p.get("value_score", 0)),
                        reasoning=p.get("reasoning", ""),
                    )
                )

            products_json = [p.model_dump() for p in products]
            if embedding:
                asyncio.create_task(run_in_threadpool(
                    cache_service.save_cache,
                    deterministic_query,
                    embedding,
                    collected_params.category or "",
                    collected_params.budget_max,
                    collected_params.budget_currency,
                    collected_params.preference,
                    products_json,
                    country,
                ))

            response = ChatResponse(
                intent="SEARCH",
                reply=_t(detected_language, "results_header"),
                products=products,
                collected_params=collected_params,
                from_cache=False,
                fallback_message=fallback_message,
            )
            asyncio.create_task(run_in_threadpool(
                _save_chat_history,
                user_id, last_message.content, image_included,
                "SEARCH", response.model_dump(),
            ))
            await emit({"type": "result", "data": response.model_dump()})

        except Exception as exc:
            logger.error("Pipeline error: %s", exc, exc_info=True)
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            await emit({"type": "error", "message": detail or "An unexpected error occurred."})

    task = asyncio.create_task(run_pipeline())

    async def generate():
        try:
            while True:
                event = await event_q.get()
                yield f"data: {json.dumps(event)}\n\n"
                if event["type"] in ("result", "error"):
                    break
        finally:
            task.cancel()

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # disable nginx buffering on Railway
            "Connection": "keep-alive",
        },
    )
