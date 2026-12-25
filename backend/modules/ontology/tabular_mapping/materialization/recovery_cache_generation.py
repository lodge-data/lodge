"""Attempt-local cache generations protect complete value proofs across commits."""

from sqlalchemy import text

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.tables.entity_timeseries_cache_generations import CACHE_GENERATION_TRIGGERS


def cache_generation_schema_revision(session):
    """Fail closed on absent/disabled/altered triggers, including disable/re-enable ABA."""
    if (
        session.execute(text("SELECT current_setting('session_replication_role')")).scalar_one()
        != "origin"
    ):
        raise ValueError("Timeline cache mutation tracking is disabled")
    rows = session.execute(
        text("""
        SELECT t.tgname,t.tgtype,t.tgenabled,t.tgoldtable,t.tgnewtable,
               t.tgqual IS NULL,t.tgargs,p.prosrc,
               t.oid,t.xmin::text,p.oid,p.xmin::text
        FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid
        WHERE t.tgrelid='entity_timeseries_cache'::regclass AND NOT t.tgisinternal
          AND t.tgname=ANY(CAST(:names AS text[])) ORDER BY t.tgname
    """),
        {"names": [f"trg_cache_generation_{event}" for event in CACHE_GENERATION_TRIGGERS]},
    ).all()
    if len(rows) != len(CACHE_GENERATION_TRIGGERS):
        raise ValueError("Timeline cache mutation tracking is incomplete")
    revisions = []
    for row in rows:
        name, kind, enabled, old, new, unconditional, args, body, *revision = row
        event = name.removeprefix("trg_cache_generation_")
        expected_kind, _, expected_body = CACHE_GENERATION_TRIGGERS[event]
        if (
            kind != expected_kind
            or enabled != "A"
            or not unconditional
            or bytes(args)
            or body != expected_body
            or old != ("old_cache_rows" if event in {"update", "delete"} else None)
            or new != ("new_cache_rows" if event in {"update", "insert"} else None)
        ):
            raise ValueError("Timeline cache mutation tracking changed")
        revisions.append((name, *revision))
    return tuple(revisions)


class CacheGenerationLock:
    """A real scoped row lock, usable only inside the transaction that acquired it."""

    def __init__(self, session, mapping, entity_id, revision):
        self.session = session
        self.transaction = session.get_transaction()
        self.savepoint = session.get_nested_transaction()
        self.scope = (mapping.id, mapping.project_id, mapping.tenant_id, mapping.project_branch_id)
        self.entity_id, self.revision = entity_id, revision

    def require_held(self, session, mapping, entity_id):
        if (
            session is not self.session
            or session.get_transaction() is not self.transaction
            or session.get_nested_transaction() is not self.savepoint
            or not session.in_transaction()
            or entity_id != self.entity_id
            or (mapping.id, mapping.project_id, mapping.tenant_id, mapping.project_branch_id)
            != self.scope
        ):
            raise ValueError("Timeline cache generation lock is outside its transaction or scope")


def lock_cache_generation(session, *, mapping, entity_id, create=False):
    """Create only metadata for an authorized entity; never certify or rewrite cache values."""
    # Compatible with ordinary cache writers; prevents trigger/table DDL during proof reads.
    session.execute(text("LOCK TABLE entity_timeseries_cache IN ROW EXCLUSIVE MODE"))
    tenant = "e.tenant_id IS NULL" if mapping.tenant_id is None else "e.tenant_id=:tenant"
    scope = f"e.id=:entity AND e.project_id=:project AND {tenant} AND " + same_scope_sql(
        "e.project_branch_id", ":branch", left_table="entities"
    )
    scope += " AND " + same_scope_sql(
        "m.project_branch_id", ":branch", left_table="tabular_ontology_mappings"
    )
    params = dict(
        entity=entity_id,
        mapping=mapping.id,
        project=mapping.project_id,
        tenant=mapping.tenant_id,
        branch=mapping.project_branch_id,
    )
    if create:
        session.execute(
            text(
                "INSERT INTO entity_timeseries_cache_generations(entity_id,mapping_id,generation) "
                f"SELECT e.id,m.id,0 FROM entities e JOIN tabular_ontology_mappings m "
                f"ON m.id=:mapping AND m.project_id=e.project_id "
                f"AND m.tenant_id IS NOT DISTINCT FROM e.tenant_id WHERE {scope} "
                "ON CONFLICT(entity_id,mapping_id) DO NOTHING"
            ),
            params,
        )
    return lock_cache_generations(session, mapping=mapping, entity_ids=[entity_id])[entity_id]


def lock_cache_generations(session, *, mapping, entity_ids):
    """Fence at most 32 authorized entity generations without cache-tuple locks."""
    keys = set(entity_ids)
    if not 0 < len(keys) <= 32:
        raise ValueError("Timeline cache generation page exceeds its bound")
    session.execute(text("LOCK TABLE entity_timeseries_cache IN ROW EXCLUSIVE MODE"))
    tenant = "e.tenant_id IS NULL" if mapping.tenant_id is None else "e.tenant_id=:tenant"
    scope = f"e.project_id=:project AND {tenant} AND " + same_scope_sql(
        "e.project_branch_id", ":branch", left_table="entities"
    )
    scope += " AND " + same_scope_sql(
        "m.project_branch_id", ":branch", left_table="tabular_ontology_mappings"
    )
    rows = session.execute(
        text(
            "SELECT g.entity_id,g.generation,g.xmin::text "
            "FROM entity_timeseries_cache_generations g "
            f"JOIN entities e ON e.id=g.entity_id "
            f"JOIN tabular_ontology_mappings m ON m.id=g.mapping_id "
            f"AND m.project_id=e.project_id AND m.tenant_id IS NOT DISTINCT FROM e.tenant_id "
            f"WHERE {scope} AND g.mapping_id=:mapping "
            "AND g.entity_id=ANY(CAST(:keys AS uuid[])) ORDER BY g.entity_id FOR SHARE OF g"
        ),
        dict(
            keys=list(keys),
            mapping=mapping.id,
            project=mapping.project_id,
            tenant=mapping.tenant_id,
            branch=mapping.project_branch_id,
        ),
    ).all()
    if {row[0] for row in rows} != keys or any(
        type(row[1]) is not int or row[1] < 0 for row in rows
    ):
        raise ValueError("Timeline cache generation owner is missing or outside recovery scope")
    return {row[0]: CacheGenerationLock(session, mapping, row[0], tuple(row[1:])) for row in rows}
