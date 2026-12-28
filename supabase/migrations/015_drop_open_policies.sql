-- 015_drop_open_policies.sql
-- After 014, RLS is on everywhere, but scrape_cache and hostile_domains were still
-- readable and writable with the public anon key: they carry permissive policies
-- that are not in the repo (006 is empty; they were most likely made in the
-- dashboard). With RLS on, any such policy re-opens the table.
--
-- The server uses the service-role key, which ignores RLS, so these three tables
-- need no policies at all. Every policy on them is dropped.

DO $$
DECLARE
    p record;
BEGIN
    FOR p IN
        SELECT schemaname, tablename, policyname
        FROM pg_policies
        WHERE schemaname = 'public'
          AND tablename IN ('scrape_cache', 'hostile_domains', 'supported_retailers')
    LOOP
        EXECUTE format('DROP POLICY IF EXISTS %I ON %I.%I', p.policyname, p.schemaname, p.tablename);
        RAISE NOTICE 'dropped policy % on %', p.policyname, p.tablename;
    END LOOP;
END $$;

-- Belt and braces: the public roles get no table rights on them either.
DO $$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['scrape_cache', 'hostile_domains', 'supported_retailers'] LOOP
        IF to_regclass('public.' || t) IS NOT NULL THEN
            EXECUTE format('REVOKE ALL ON TABLE public.%I FROM anon, authenticated', t);
        END IF;
    END LOOP;
END $$;
