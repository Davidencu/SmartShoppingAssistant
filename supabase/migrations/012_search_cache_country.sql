-- 012_search_cache_country.sql
-- The semantic search cache did not record WHERE a search was made, so a user in
-- Germany could be served the cached results of a user in Romania (wrong shops,
-- wrong currency, products that don't ship to them). Cache entries are now keyed
-- by the user's country as well.
--
-- Existing rows get country = '' and therefore never match a real country; they
-- expire on their own within 6 hours.

ALTER TABLE public.search_cache
    ADD COLUMN IF NOT EXISTS country TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS search_cache_country_idx
    ON public.search_cache (country, category, expires_at);

-- Replace the lookup function. The old signature is dropped first: leaving both
-- would create two overloads and PostgREST would refuse to pick one.
DROP FUNCTION IF EXISTS public.find_similar_search(
    extensions.vector(768), TEXT, DECIMAL, TEXT, FLOAT
);

CREATE OR REPLACE FUNCTION public.find_similar_search(
    query_vec         extensions.vector(768),
    p_category        TEXT,
    p_budget_max      DECIMAL      DEFAULT NULL,
    p_budget_currency TEXT         DEFAULT NULL,
    p_threshold       FLOAT        DEFAULT 0.92,
    p_country         TEXT         DEFAULT ''
)
RETURNS TABLE (
    id           UUID,
    results_json JSONB,
    similarity   FLOAT
)
LANGUAGE sql STABLE SET search_path = public, extensions
AS $$
    SELECT
        sc.id,
        sc.results_json,
        1 - (sc.query_embedding <=> query_vec) AS similarity
    FROM public.search_cache sc
    WHERE
        sc.expires_at > NOW()
        AND sc.country = LOWER(p_country)
        AND LOWER(sc.category) = LOWER(p_category)
        AND (
            p_budget_max IS NULL
            OR p_budget_currency IS NULL
            OR sc.budget_currency != p_budget_currency
            OR sc.budget_max <= p_budget_max
        )
        AND 1 - (sc.query_embedding <=> query_vec) > p_threshold
    ORDER BY sc.query_embedding <=> query_vec
    LIMIT 1;
$$;
