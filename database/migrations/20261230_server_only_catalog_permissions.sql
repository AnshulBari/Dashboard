-- Crease browsers use the read-only FastAPI surface, never Supabase REST.
-- Run as the catalog owner, inside the migration caller's transaction.
-- Preserve trusted server/maintenance grants and every data row.
DO $security$
DECLARE
    relation record;
    web_roles text := 'PUBLIC';
    web_role text;
BEGIN
    FOREACH web_role IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = web_role) THEN
            web_roles := web_roles || ', ' || quote_ident(web_role);
        END IF;
    END LOOP;

    FOR relation IN
        SELECT n.nspname, c.relname, c.relkind
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'S')
          AND c.relowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
    LOOP
        IF relation.relkind IN ('r', 'p') THEN
            EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', relation.nspname, relation.relname);
        END IF;
        IF relation.relkind = 'S' THEN
            EXECUTE format('REVOKE ALL PRIVILEGES ON SEQUENCE %I.%I FROM %s',
                           relation.nspname, relation.relname, web_roles);
        ELSE
            -- Views must also lose direct grants: owner-executed views can
            -- otherwise bypass the base tables' row security.
            EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE %I.%I FROM %s',
                           relation.nspname, relation.relname, web_roles);
        END IF;
    END LOOP;

    -- Per-schema REVOKE cannot undo a global default grant. Remove both,
    -- leaving all other role grants (including trusted server roles) intact.
    EXECUTE format('ALTER DEFAULT PRIVILEGES REVOKE ALL ON TABLES FROM %s', web_roles);
    EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM %s', web_roles);
    EXECUTE format('ALTER DEFAULT PRIVILEGES REVOKE ALL ON SEQUENCES FROM %s', web_roles);
    EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM %s', web_roles);
END
$security$;

NOTIFY pgrst, 'reload schema';
