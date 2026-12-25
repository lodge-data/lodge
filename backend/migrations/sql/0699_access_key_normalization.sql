-- Identifier namespaces can preserve case (for example URL paths). Never fold
-- two such identities into the same authorization key during migration.
ALTER TABLE access_dimensions ADD COLUMN case_sensitive boolean NOT NULL DEFAULT false;
CREATE FUNCTION lodge_private.guard_dimension_case() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    RAISE EXCEPTION 'access dimension comparison mode is immutable' USING ERRCODE='23514';
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.guard_dimension_case() FROM PUBLIC;
CREATE TRIGGER lodge_dimension_case_immutable BEFORE UPDATE OF case_sensitive ON access_dimensions
    FOR EACH ROW WHEN(OLD.case_sensitive IS DISTINCT FROM NEW.case_sensitive)
    EXECUTE FUNCTION lodge_private.guard_dimension_case();
