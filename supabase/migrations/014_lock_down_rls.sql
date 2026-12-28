-- 014_lock_down_rls.sql
-- Close the access-control gap: anyone holding the public anon key (it ships in the
-- website) could read, and probably change, scrape_cache, hostile_domains and
-- supported_retailers.
--
-- Only the server talks to the database, and it uses the service-role key, which
-- bypasses Row Level Security. So the rule is simple: RLS ON, NO policies, on every
-- table in the public schema. The website never queries tables directly.
--
-- Written defensively: tables and functions that don't exist are skipped.

-- 1. supported_retailers: drop the policy that allowed everyone (USING (true)).
DO $$
BEGIN
    IF to_regclass('public.supported_retailers') IS NOT NULL THEN
        DROP POLICY IF EXISTS "service_role_full_access" ON public.supported_retailers;
    END IF;
END $$;

-- 2. RLS on every table in the public schema (covers scrape_cache, hostile_domains
--    and anything created by hand in the dashboard).
DO $$
DECLARE
    t record;
BEGIN
    FOR t IN
        SELECT c.relname
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
    LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t.relname);
    END LOOP;
END $$;

-- 3. The database functions are only for the server: take them away from the
--    public roles. (They run with the caller's rights, so RLS already blocks the
--    anon key; this removes the endpoint as well.)
DO $$
DECLARE
    f record;
BEGIN
    FOR f IN
        SELECT p.oid::regprocedure AS sig
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'public'
          AND p.proname IN ('find_similar_search', 'match_catalog_query', 'increment_serpapi_usage')
    LOOP
        EXECUTE format('REVOKE EXECUTE ON FUNCTION %s FROM PUBLIC, anon, authenticated', f.sig);
        EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO service_role', f.sig);
    END LOOP;
END $$;
