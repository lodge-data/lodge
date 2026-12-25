"""Scan a project in keyset batches and compare each entity with its rebuild.

Everything runs on one connection inside a read-only transaction, and each
batch loads only its own entities' rows, so memory is bounded by the batch
size and not by the project.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.entity_ledger.fold import LedgerRow
from backend.modules.ontology.entity_ledger.kinds import LEDGER_KINDS
from backend.modules.ontology.rebuild_compare.decisions import compare_decisions
from backend.modules.ontology.rebuild_compare.rebuild import (
    EntityInputs,
    SourceMention,
    compare_base,
    compare_fold,
    compare_layers,
    origin_of,
)
from backend.modules.ontology.rebuild_compare.report import ORIGIN_UNVERIFIABLE, Digester, Report

DEFAULT_BATCH = 2000
_LEDGER_KINDS = list(LEDGER_KINDS)


def begin_read_only(connection: Connection, tenant_id: uuid.UUID | None) -> None:
    """Make the open transaction read-only, and scope it to ``tenant_id`` when given.

    ``set_config`` turns read only on at any point of a transaction and it stays
    on until the transaction ends, so this works after the connection has
    stamped the caller's identity (``access_settings``) with its own query.
    """

    connection.execute(text("SELECT set_config('transaction_read_only', 'on', true)"))
    if tenant_id is not None:
        connection.execute(
            text("SELECT set_config('lodge.tenant_id', :tenant, true)"), {"tenant": str(tenant_id)}
        )


def rebuild_compare(
    connection: Connection,
    project_id: uuid.UUID,
    *,
    batch_size: int = DEFAULT_BATCH,
    digest: Digester | None = None,
    branch_id: uuid.UUID | None = None,
) -> Report:
    """Compare every Main entity of ``project_id`` with its rebuild.

    With ``branch_id``, compare that branch's entities and the Main entities it
    did not fork instead. A working copy rebuilds from the ledger of the Main
    entity it forked plus its own rows.
    """

    digest = digest or Digester()
    report = Report(project_id)
    with selected_branch_scope(branch_id), Session(connection) as reader:
        revision_id = active_entity_graph_revision_id(reader, project_id=project_id)
    after = uuid.UUID(int=0)
    while True:
        rows = (
            connection.execute(
                text(_scoped(_ENTITIES, branch_id)),
                {"project": project_id, "after": after, "limit": batch_size, "branch": branch_id},
            )
            .mappings()
            .all()
        )
        if not rows:
            break
        after = rows[-1]["id"]
        for inputs in _load_batch(connection, project_id, rows, branch_id, revision_id):
            report.entities_scanned += 1
            origin = origin_of(inputs)
            report.origins[origin] += 1
            mismatches = compare_layers(inputs, digest) + compare_fold(inputs, digest)
            report.layers_checked["profile_layers"] += 1
            if origin != ORIGIN_UNVERIFIABLE:
                mismatches += compare_base(inputs, origin, digest)
                report.layers_checked["base_fields"] += 1
            report.mismatches.extend(mismatches)
    compare_decisions(
        connection,
        project_id,
        report,
        batch_size=batch_size,
        branch_id=branch_id,
        revision_id=revision_id,
    )
    return report


def _load_batch(
    connection: Connection,
    project_id: uuid.UUID,
    rows: Sequence[Any],
    branch_id: uuid.UUID | None,
    revision_id: uuid.UUID | None,
) -> list[EntityInputs]:
    ids = [row["id"] for row in rows]
    forked: dict[uuid.UUID, uuid.UUID] = {}
    if branch_id is not None:
        forked = {
            copy: logical
            for copy, logical in connection.execute(
                text(
                    "SELECT resource_id, logical_resource_id FROM project_branch_changes "
                    "WHERE branch_id = :branch AND resource_kind = 'entity' "
                    "AND resource_id = ANY(:ids) AND resource_id <> logical_resource_id"
                ),
                {"branch": branch_id, "ids": ids},
            )
        }
    reads = list({*ids, *forked.values()})
    params = {"project": project_id, "ids": reads, "branch": branch_id, "revision": revision_id}

    def sql(template: str) -> Any:
        return text(_scoped(template, branch_id))

    def sources_of(entity_id: uuid.UUID) -> list[tuple[uuid.UUID, bool]]:
        """Entity ids to read for ``entity_id``, with whether only Main's rows count."""

        logical = forked.get(entity_id)
        return [(logical, True), (entity_id, False)] if logical else [(entity_id, False)]

    profile_rows = {
        (r["entity_id"]): r for r in connection.execute(sql(_PROFILES), params).mappings()
    }
    profiles = {
        entity_id: next(
            (
                profile_rows[source]
                for source, _ in reversed(sources_of(entity_id))
                if source in profile_rows
            ),
            None,
        )
        for entity_id in ids
    }
    ledger_rows = list(
        connection.execute(sql(_LEDGER), {**params, "kinds": _LEDGER_KINDS}).mappings()
    )
    ledger: dict[uuid.UUID, list[LedgerRow]] = {}
    for entity_id in ids:
        merged: dict[tuple[str, str | None, str], LedgerRow] = {}
        for source, main_only in sources_of(entity_id):
            for r in ledger_rows:
                if r["source_asset_id"] != source or (main_only and r["is_branch"]):
                    continue
                key = (r["source_asset_kind"], r["write_scope"], r["contribution_key"])
                merged[key] = LedgerRow(*key, r["entity_properties"] or {})
        ledger[entity_id] = list(merged.values())
    mention_rows = list(
        connection.execute(sql(_MENTIONS), {**params, "kinds": _LEDGER_KINDS}).mappings()
    )
    mentions: dict[uuid.UUID, list[SourceMention]] = {}
    for entity_id in ids:
        mentions[entity_id] = [
            SourceMention(
                r["id"],
                r["created_at"],
                r["evidence_text"],
                r["entity_name"],
                r["source_asset_kind"],
                r["source_asset_id"],
                r["entity_properties"] or {},
            )
            for source, main_only in sources_of(entity_id)
            for r in mention_rows
            if r["canonical_entity_id"] == source and not (main_only and r["is_branch"])
        ]
    protected: dict[uuid.UUID, set[str]] = defaultdict(set)
    for r in connection.execute(text(_PROTECTED), params).mappings():
        protected[r["entity_id"]].add(r["property_name"])
    members: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for r in connection.execute(sql(_MEMBERS), params).mappings():
        members[r["canonical_entity_id"]].add(r["member_entity_id"])
    fold_members = {
        _member(entry)
        for row in rows
        for entry in (row["fold_provenance"] or {}).values()
        if _member(entry) is not None
    }
    existing = {
        r[0]
        for r in connection.execute(
            text("SELECT id FROM entities WHERE id = ANY(:ids)"), {"ids": list(fold_members)}
        )
    }
    batch = []
    for row in rows:
        profile = profiles.get(row["id"])
        batch.append(
            EntityInputs(
                id=row["id"],
                canonical_name=row["canonical_name"],
                aliases=list(row["aliases"] or []),
                properties=dict(row["properties"] or {}),
                mention_count=row["mention_count"],
                source_documents=list(row["source_documents"] or []),
                context_summary=row["context_summary"] or "",
                fold_provenance=dict(row["fold_provenance"] or {}),
                user_overrides=dict(profile["user_overrides"] or {}) if profile else {},
                action_writeback=dict(profile["action_writeback"] or {}) if profile else {},
                held_properties=set(row["held_properties"] or []),
                held_override_properties=set(profile["held_override_properties"] or [])
                if profile
                else set(),
                held_override_summary=bool(profile and profile["held_override_summary"]),
                held_action_properties=set(profile["held_action_properties"] or [])
                if profile
                else set(),
                held_action_provenance=set(profile["held_action_provenance"] or [])
                if profile
                else set(),
                protected_properties=protected[row["id"]],
                ledger=ledger[row["id"]],
                mentions=mentions[row["id"]],
                members=members[row["id"]],
                existing_fold_members=existing,
            )
        )
    return batch


def _member(entry: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(entry[0]))
    except (TypeError, ValueError, IndexError):
        return None


_ENTITIES = """
SELECT e.id, e.canonical_name, e.context_summary, e.aliases,
       e.properties::jsonb AS properties, e.mention_count,
       e.source_documents, e.fold_provenance,
       ARRAY(SELECT substr(f.key, 10) FROM jsonb_each(
                 CASE WHEN jsonb_typeof(e.fold_provenance) = 'object' THEN e.fold_provenance
                      ELSE '{}'::jsonb END) f
             WHERE f.key LIKE 'property:%'
               AND md5((e.properties::jsonb -> substr(f.key, 10))::text) = f.value ->> 1
            ) AS held_properties
FROM entities e
WHERE e.project_id = :project AND @MAIN_E@ AND e.id > :after
ORDER BY e.id LIMIT :limit
"""

_PROFILES = """
SELECT p.entity_id, p.user_overrides, p.action_writeback, @IS_BRANCH_P@ AS is_branch,
  ARRAY(SELECT substr(f.key, 18) FROM jsonb_each(coalesce(e.fold_provenance, '{}'::jsonb)) f
        WHERE f.key LIKE 'profile:override:%'
          AND md5((p.user_overrides -> 'properties' -> substr(f.key, 18))::text) = f.value ->> 1
       ) AS held_override_properties,
  coalesce(md5((p.user_overrides -> 'summary')::text)
             = e.fold_provenance -> 'profile:summary' ->> 1, false) AS held_override_summary,
  ARRAY(SELECT substr(f.key, 16) FROM jsonb_each(coalesce(e.fold_provenance, '{}'::jsonb)) f
        WHERE f.key LIKE 'profile:action:%'
          AND md5((p.action_writeback -> 'properties' -> substr(f.key, 16))::text) = f.value ->> 1
       ) AS held_action_properties,
  ARRAY(SELECT substr(f.key, 20) FROM jsonb_each(coalesce(e.fold_provenance, '{}'::jsonb)) f
        WHERE f.key LIKE 'profile:actionprov:%'
          AND md5((p.action_writeback -> 'provenance' -> substr(f.key, 20))::text) = f.value ->> 1
       ) AS held_action_provenance
FROM entity_profiles p JOIN entities e ON e.id = p.entity_id
WHERE p.project_id = :project AND @MAIN_P@ AND p.entity_id = ANY(:ids)
"""

_LEDGER = """
SELECT source_asset_id, source_asset_kind, write_scope, contribution_key, entity_properties,
       @IS_BRANCH_C@ AS is_branch
FROM ontology_entity_contributions
WHERE project_id = :project AND @MAIN_C@
  AND source_asset_kind = ANY(:kinds) AND source_asset_id = ANY(:ids)
"""

_MENTIONS = """
SELECT id, created_at, evidence_text, canonical_entity_id, entity_name, source_asset_kind,
       source_asset_id, entity_properties, @IS_BRANCH_C@ AS is_branch
FROM ontology_entity_contributions
WHERE project_id = :project AND @MAIN_C@ AND status = 'projected'
  AND NOT (source_asset_kind = ANY(:kinds)) AND canonical_entity_id = ANY(:ids)
"""

_PROTECTED = """
SELECT entity_id, property_name FROM entity_restricted_properties WHERE entity_id = ANY(:ids)
"""

_MEMBERS = """
SELECT m.canonical_entity_id, m.member_entity_id
FROM entity_graph_effective_memberships m
WHERE m.revision_id = CAST(:revision AS uuid) AND m.canonical_entity_id = ANY(:ids)
  AND m.member_entity_id <> m.canonical_entity_id
"""


_FORKED = (
    "(SELECT logical_resource_id FROM project_branch_changes WHERE branch_id = :branch "
    "AND resource_kind = 'entity' AND resource_id <> logical_resource_id)"
)


def _scoped(sql: str, branch_id: uuid.UUID | None) -> str:
    """Scope a query to Main, or to ``branch_id`` plus the Main rows it did not fork.

    Main uses the shared ownership rule (a merged branch's rows are Main's).
    """

    main_e = main_owned_sql("e", table="entities")
    main_p = main_owned_sql("p", table="entity_profiles")
    main_c = main_owned_sql(None, table="ontology_entity_contributions")
    if branch_id is None:
        replacements = {
            "@MAIN_E@": main_e,
            "@MAIN_P@": main_p,
            "@MAIN_C@": main_c,
            "@IS_BRANCH_P@": "false",
            "@IS_BRANCH_C@": "false",
        }
    else:
        replacements = {
            "@MAIN_E@": f"(({main_e} AND e.id NOT IN {_FORKED}) OR e.project_branch_id = :branch)",
            "@MAIN_P@": f"({main_p} OR p.project_branch_id = :branch)",
            "@MAIN_C@": f"({main_c} OR project_branch_id = :branch)",
            "@IS_BRANCH_P@": "coalesce(p.project_branch_id = :branch, false)",
            "@IS_BRANCH_C@": "coalesce(project_branch_id = :branch, false)",
        }
    for marker, text_ in replacements.items():
        sql = sql.replace(marker, text_)
    return sql
