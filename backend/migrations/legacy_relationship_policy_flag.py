"""Database-maintained policy presence for leakproof relationship reads."""

POLICY_FLAG_FUNCTION = """
CREATE OR REPLACE FUNCTION stamp_relationship_policy_flag() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.has_policy_carrier := (NEW.properties -> '__lodge_policy__') IS NOT NULL;
    RETURN NEW;
END;
$$
"""
POLICY_FLAG_TRIGGER = """
CREATE OR REPLACE TRIGGER stamp_relationship_policy_flag
BEFORE INSERT OR UPDATE OF properties, has_policy_carrier ON entity_relationships
FOR EACH ROW EXECUTE FUNCTION stamp_relationship_policy_flag()
"""
