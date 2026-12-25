"""Run the real claim builders in a disposable, non-committing preview transaction."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from typing import Any

import sqlparse
from sqlalchemy import event, text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.events.bus import deferred_dispatch

PAGE = 500
POLICY_COLUMNS = ("access_tuple_id", "own_access_tuple_id")
Store = Callable[[str, list[dict[str, Any]]], None]


class PreviewIsolationError(RuntimeError):
    """A builder attempted to escape its disposable claim preview."""


class _DiscardPreview(Exception):
    """Discard deferred event dispatch after extracting the complete private proposal."""


def _deny_commit(session: Session) -> None:
    raise PreviewIsolationError("A claim preview cannot commit source changes")


def _deny_transaction_sql(connection, cursor, statement, parameters, context, executemany):
    # A textual COMMIT bypasses Session.before_commit. Builders receive this
    # connection only through their session, so reject transaction controls at
    # its execution boundary too.
    if re.search(r"\b(?:COMMIT|END|PREPARE|ROLLBACK|ABORT)\b", statement, re.I):
        for part in sqlparse.split(sqlparse.format(statement, strip_comments=True)):
            if re.match(r"\s*(?:COMMIT|END|PREPARE\s+TRANSACTION|ROLLBACK|ABORT)\b", part, re.I):
                raise PreviewIsolationError("A claim preview cannot commit source changes")


def run_builders(
    session: Session,
    contract: EntityResolutionContract,
    checkpoint: Callable[[], None],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> None:
    """Keep the same four builders and branch as the ordinary resolution preflight."""
    from backend.modules.ontology.document_authority.claims import (
        backfill_document_authority_identifier_claims_for_project,
    )
    from backend.modules.ontology.document_context_identifiers.claims import (
        backfill_document_context_identifier_claims_for_project,
    )
    from backend.modules.ontology.identity_resolution.claims.claims import (
        backfill_identifier_claims_for_project,
    )
    from backend.modules.ontology.tabular_mapping.identifiers.claims import (
        backfill_source_defined_identifier_claims_for_project,
    )

    builders = (
        (
            backfill_source_defined_identifier_claims_for_project,
            backfill_document_context_identifier_claims_for_project,
            backfill_document_authority_identifier_claims_for_project,
        )
        if (contract.metadata_json or {}).get("source_defined")
        else (backfill_identifier_claims_for_project,)
    )
    for builder in builders:
        checkpoint()
        builder(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=contract.entity_type_name,
        )
        session.flush()
        checkpoint()


def _shadow(session: Session, project_id: uuid.UUID) -> None:
    session.execute(
        text(
            "CREATE TEMP TABLE entity_identifier_claims "
            "(LIKE public.entity_identifier_claims INCLUDING ALL) ON COMMIT DROP"
        )
    )
    # Policy caches belong to the live record guards, not to a proposed claim.
    columns = set(
        session.scalars(
            text(
                "SELECT attname FROM pg_attribute WHERE "
                "attrelid='pg_temp.entity_identifier_claims'::regclass "
                "AND attnum>0 AND NOT attisdropped"
            )
        )
    )
    for name in POLICY_COLUMNS:
        if name in columns:
            session.execute(
                text(
                    "ALTER TABLE pg_temp.entity_identifier_claims "
                    f"ALTER COLUMN {name} DROP NOT NULL"
                )
            )
    _foreign_keys(session)
    session.execute(
        text(
            "INSERT INTO pg_temp.entity_identifier_claims "
            "SELECT * FROM public.entity_identifier_claims WHERE project_id=:p"
        ),
        {"p": project_id},
    )
    session.execute(
        text(
            "CREATE TEMP TABLE lodge_claim_preview_before ON COMMIT DROP AS "
            "SELECT id,to_jsonb(c)-CAST(:policy AS text[]) AS payload "
            "FROM pg_temp.entity_identifier_claims c"
        ),
        {"policy": list(POLICY_COLUMNS)},
    )
    session.execute(text("CREATE UNIQUE INDEX ON pg_temp.lodge_claim_preview_before(id)"))
    session.execute(
        text(
            "CREATE TEMP TABLE lodge_namespace_preview_before ON COMMIT DROP AS "
            "SELECT id,to_jsonb(n) AS payload FROM public.identity_namespaces n"
        )
    )
    session.execute(text("CREATE UNIQUE INDEX ON pg_temp.lodge_namespace_preview_before(id)"))


def _foreign_keys(session: Session) -> None:
    # PostgreSQL disallows temporary-table FKs to permanent tables. Preserve
    # the real FK checks over each statement's NEW rows instead of silently
    # previewing invalid claims or copying every referenced source table.
    checks = session.scalars(
        text("""
        SELECT format('IF EXISTS(SELECT 1 FROM preview_claim_rows c WHERE %s AND NOT EXISTS '
            '(SELECT 1 FROM %I.%I p WHERE %s)) THEN RAISE EXCEPTION '
            '''Claim preview violates source foreign key'' USING ERRCODE=''23503''; END IF;',
            string_agg(format('c.%I IS NOT NULL',a.attname),' AND ' ORDER BY k.ordinality),
            ns.nspname,parent.relname,
            string_agg(format('p.%I=c.%I',b.attname,a.attname),' AND ' ORDER BY k.ordinality))
        FROM pg_constraint f JOIN pg_class parent ON parent.oid=f.confrelid
        JOIN pg_namespace ns ON ns.oid=parent.relnamespace
        CROSS JOIN LATERAL unnest(f.conkey,f.confkey)
            WITH ORDINALITY k(local,foreign_key,ordinality)
        JOIN pg_attribute a ON a.attrelid=f.conrelid AND a.attnum=k.local
        JOIN pg_attribute b ON b.attrelid=f.confrelid AND b.attnum=k.foreign_key
        WHERE f.conrelid='public.entity_identifier_claims'::regclass AND f.contype='f'
        GROUP BY f.oid,ns.nspname,parent.relname ORDER BY f.oid
    """)
    ).all()
    session.execute(
        text(
            "CREATE FUNCTION pg_temp.check_claim_preview_foreign_keys() RETURNS trigger "
            "LANGUAGE plpgsql AS $preview$ BEGIN "
            + " ".join(checks)
            + " RETURN NULL; END $preview$"
        )
    )
    for operation in ("INSERT", "UPDATE"):
        session.execute(
            text(
                f"CREATE TRIGGER preview_fk_{operation.lower()} AFTER {operation} "
                "ON pg_temp.entity_identifier_claims REFERENCING NEW TABLE AS preview_claim_rows "
                "FOR EACH STATEMENT EXECUTE FUNCTION pg_temp.check_claim_preview_foreign_keys()"
            )
        )


def _changes(session: Session, project_id: uuid.UUID, kind: str):
    if kind == "claim":
        before = "pg_temp.lodge_claim_preview_before"
        after = "pg_temp.entity_identifier_claims"
        payload = "to_jsonb(a)-CAST(:policy AS text[])"
        predicate = "a.project_id=:p"
    else:
        before = "pg_temp.lodge_namespace_preview_before"
        after = "public.identity_namespaces"
        payload = "to_jsonb(a)"
        predicate = "true"
    return (
        session.execute(
            text(
                f"WITH after AS (SELECT id,{payload} AS payload FROM {after} a WHERE {predicate}) "
                "SELECT coalesce(b.id,a.id) AS id,b.payload AS before,a.payload AS after "
                f"FROM {before} b "
                "FULL JOIN after a USING(id) WHERE b.payload IS DISTINCT FROM a.payload "
                "ORDER BY coalesce(b.id,a.id)"
            ),
            {"policy": list(POLICY_COLUMNS), "p": project_id},
        )
        .mappings()
        .yield_per(PAGE)
    )


def preview_claim_delta(
    session: Session,
    contract_id: uuid.UUID,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    store: Store,
    checkpoint: Callable[[], None],
    sources: Callable[[Session], None],
) -> int:
    """Persist exact proposals via independent sessions; roll back every live preview write.

    The caller starts with a fresh owner session. Proposal batches and source
    pins stay private and cannot be approved until their final evidence fence.
    """
    session.rollback()
    connection = session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    contract = session.get(EntityResolutionContract, contract_id)
    if (
        contract is None
        or not contract.enabled
        or contract.project_id not in (None, project_id)
        or contract.tenant_id not in (None, tenant_id)
    ):
        raise PreviewIsolationError("The exact resolution contract is no longer active")
    count = 0
    event.listen(session, "before_commit", _deny_commit)
    event.listen(connection, "commit", _deny_commit)
    event.listen(connection, "rollback", _deny_commit)
    event.listen(connection, "before_cursor_execute", _deny_transaction_sql)
    try:
        with deferred_dispatch():
            _shadow(session, project_id)
            run_builders(session, contract, checkpoint, project_id=project_id, tenant_id=tenant_id)
            # A public-qualified or fixed-search-path writer must not silently
            # produce a proposal outside the shadow relation.
            escaped = session.scalar(
                text(
                    "WITH live AS (SELECT id,to_jsonb(c)-CAST(:policy AS text[]) AS payload "
                    "FROM public.entity_identifier_claims c WHERE project_id=:p) "
                    "SELECT EXISTS(SELECT 1 FROM live l "
                    "FULL JOIN pg_temp.lodge_claim_preview_before b "
                    "USING(id) WHERE l.payload IS DISTINCT FROM b.payload)"
                ),
                {"p": project_id, "policy": list(POLICY_COLUMNS)},
            )
            if escaped:
                raise PreviewIsolationError("A claim writer escaped its preview relation")
            for kind in ("namespace", "claim"):
                batch = []
                for row in _changes(session, project_id, kind):
                    batch.append(dict(row))
                    if len(batch) == PAGE:
                        store(kind, batch)
                        count += len(batch)
                        batch = []
                        checkpoint()
                if batch:
                    store(kind, batch)
                    count += len(batch)
                    checkpoint()
            sources(session)
            raise _DiscardPreview()
    except _DiscardPreview:
        return count
    finally:
        # Rollback also removes the temporary shadow and all namespace/event/
        # outbox changes. A failed private proposal commit cannot expose them.
        event.remove(session, "before_commit", _deny_commit)
        event.remove(connection, "commit", _deny_commit)
        event.remove(connection, "rollback", _deny_commit)
        event.remove(connection, "before_cursor_execute", _deny_transaction_sql)
        session.rollback()
