-- 013_catalog.sql
-- Product catalog: products found by SerpApi, the shop offers for them (with direct
-- shop URLs), a price history, and a record of which search queries already have
-- catalog entries. Searches that match a known query are answered from the catalog
-- with no SerpApi call; a background job keeps prices and stock fresh.
--
-- Row Level Security is enabled with NO policies on every table here, so only the
-- server (service-role key) can read or write them. (Tables 005/006 predate this
-- rule and are still open, see the README "Security" section.)

-- ─── Products (one row per real product) ─────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.catalog_products (
    id                UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    google_product_id TEXT        UNIQUE,            -- product_id from Google Shopping (SerpApi)
    title             TEXT        NOT NULL,
    brand             TEXT,
    gtin              TEXT,                          -- barcode read from a shop page (JSON-LD)
    mpn               TEXT,
    image_url         TEXT,
    category          TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS catalog_products_gtin_idx ON public.catalog_products (gtin)
    WHERE gtin IS NOT NULL;

-- ─── Offers (one row per product per shop page) ──────────────────────────────
CREATE TABLE IF NOT EXISTS public.catalog_offers (
    id            UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id    UUID        NOT NULL REFERENCES public.catalog_products(id) ON DELETE CASCADE,
    url           TEXT        NOT NULL UNIQUE,       -- direct link to the shop's product page
    domain        TEXT        NOT NULL,
    shop_name     TEXT,
    price         NUMERIC,
    currency      TEXT,
    availability  TEXT,                              -- 'In Stock' / 'Out of Stock' / NULL = unknown
    rating        NUMERIC,
    review_count  INTEGER,
    facts         JSONB       NOT NULL DEFAULT '{}', -- parsed page facts (delivery, shipping, name, ...)
    source        TEXT        NOT NULL DEFAULT 'serpapi',   -- 'serpapi' or 'page'
    verified      BOOLEAN     NOT NULL DEFAULT FALSE,       -- TRUE once the shop page itself was read
    last_checked  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_shown    TIMESTAMPTZ,
    fail_count    INTEGER     NOT NULL DEFAULT 0,
    active        BOOLEAN     NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS catalog_offers_product_idx ON public.catalog_offers (product_id);
CREATE INDEX IF NOT EXISTS catalog_offers_refresh_idx
    ON public.catalog_offers (active, last_checked);

-- ─── Price history (a row is written only when price or stock changes) ───────
CREATE TABLE IF NOT EXISTS public.catalog_price_history (
    id           BIGSERIAL   PRIMARY KEY,
    offer_id     UUID        NOT NULL REFERENCES public.catalog_offers(id) ON DELETE CASCADE,
    price        NUMERIC,
    currency     TEXT,
    availability TEXT,
    recorded_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS catalog_price_history_offer_idx
    ON public.catalog_price_history (offer_id, recorded_at DESC);

-- ─── Queries already answered by SerpApi ─────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.catalog_queries (
    id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    query_key   TEXT        NOT NULL,                 -- normalised search words
    country     TEXT        NOT NULL DEFAULT '',
    embedding   extensions.vector(768),
    product_ids UUID[]      NOT NULL DEFAULT '{}',
    fetched_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_used   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    hits        INTEGER     NOT NULL DEFAULT 0,
    UNIQUE (query_key, country)
);

CREATE INDEX IF NOT EXISTS catalog_queries_embedding_idx
    ON public.catalog_queries USING ivfflat (embedding extensions.vector_cosine_ops)
    WITH (lists = 50);

-- ─── SerpApi usage counter (monthly quota guard) ─────────────────────────────
CREATE TABLE IF NOT EXISTS public.api_usage (
    month      TEXT        PRIMARY KEY,               -- 'YYYY-MM'
    serpapi    INTEGER     NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE OR REPLACE FUNCTION public.increment_serpapi_usage(p_month TEXT, p_n INTEGER DEFAULT 1)
RETURNS INTEGER
LANGUAGE sql
AS $$
    INSERT INTO public.api_usage (month, serpapi) VALUES (p_month, p_n)
    ON CONFLICT (month) DO UPDATE
        SET serpapi = public.api_usage.serpapi + EXCLUDED.serpapi, updated_at = NOW()
    RETURNING serpapi;
$$;

-- ─── Find an earlier query with a similar meaning ────────────────────────────
CREATE OR REPLACE FUNCTION public.match_catalog_query(
    query_vec      extensions.vector(768),
    p_country      TEXT,
    p_threshold    FLOAT   DEFAULT 0.92,
    p_max_age_hours INTEGER DEFAULT 168
)
RETURNS TABLE (
    id          UUID,
    query_key   TEXT,
    product_ids UUID[],
    fetched_at  TIMESTAMPTZ,
    similarity  FLOAT
)
LANGUAGE sql STABLE SET search_path = public, extensions
AS $$
    SELECT
        q.id, q.query_key, q.product_ids, q.fetched_at,
        1 - (q.embedding <=> query_vec) AS similarity
    FROM public.catalog_queries q
    WHERE q.country = LOWER(p_country)
      AND q.embedding IS NOT NULL
      AND q.fetched_at > NOW() - make_interval(hours => p_max_age_hours)
      AND 1 - (q.embedding <=> query_vec) > p_threshold
    ORDER BY q.embedding <=> query_vec
    LIMIT 1;
$$;

-- ─── RLS: enabled, no policies → server (service role) only ──────────────────
ALTER TABLE public.catalog_products      ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.catalog_offers        ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.catalog_price_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.catalog_queries       ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.api_usage             ENABLE ROW LEVEL SECURITY;
