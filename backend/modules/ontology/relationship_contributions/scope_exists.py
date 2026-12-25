"""Indexed existence check for a relationship write scope.

``ontology_relationship_evidence`` unions physical contributions, compact
assertions joined to their entity contributions, and bundles unnested with
``CROSS JOIN LATERAL``. Scope predicates do not push into the assertion and
bundle branches, so probing the view for a fresh mapping scans every branch
before returning no row. Each branch of the
view is instead probed here on its concrete table through an index prefix,
with the same scope derivation the view uses.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import (
    branch_owned_sql,
    main_owned_sql,
    owned_namespace_ids_sql,
)
from backend.core.ontology.branch_visibility_arms import main_arms_sql
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    require_projection_envelope,
)
from backend.modules.ontology.relationship_contributions.tabular_assertions import (
    tabular_mapping_id_for_relationship_scope,
)


def _null_safe_equals(column: str, param: str, value: uuid.UUID | None) -> str:
    # ``IS NOT DISTINCT FROM`` is not an indexable operator; an explicit
    # ``IS NULL`` / ``=`` keeps every probe on a btree prefix.
    return f"{column} IS NULL" if value is None else f"{column} = :{param}"


def _owned(alias: str, table: str, branch_id: uuid.UUID | None) -> str:
    # Main's rows include merged member branches' rows (branch_visibility).
    if branch_id is None:
        return main_owned_sql(alias, table=table)
    return branch_owned_sql(alias)


def _namespaces(branch_id: uuid.UUID | None) -> str:
    # Main's bundles and assertions include merged member branches'.
    return owned_namespace_ids_sql(branch_id, param="project_branch_id")


def _physical_contribution_sqls(
    tenant_id: uuid.UUID | None, branch_id: uuid.UUID | None
) -> list[str]:
    # Prefix of uq_ontology_relationship_contribution_scope, one probe per
    # owner arm: an OR of the arms would give up the exact index prefix.
    table = "ontology_relationship_contributions"
    arms = main_arms_sql(table, table=table) if branch_id is None else [branch_owned_sql(table)]
    return [
        f"""
        SELECT 1
        FROM {table}
        WHERE {_null_safe_equals("tenant_id", "tenant_id", tenant_id)}
          AND project_id = :project_id
          AND {arm}
          AND source_asset_kind = :source_asset_kind
          AND source_asset_id = :source_asset_id
          AND write_scope = :write_scope
        LIMIT 1
    """
        for arm in arms
    ]


def _bundle_sql(tenant_id: uuid.UUID | None, branch_id: uuid.UUID | None) -> str:
    # Bundles: prefix of uq_tabular_relationship_bundle_source_row. Source rows:
    # ix_entity_tabular_contrib_row (tenant_id, mapping_id, row_key). The
    # remaining joins and array expansion mirror the bundled evidence view.
    # Evidence survives projection reuse and missing target entities.
    source_tenant = _null_safe_equals("source_row.tenant_id", "tenant_id", tenant_id)
    source_branch = _owned("source_row", "entity_tabular_contributions", branch_id)
    return f"""
        SELECT 1
        FROM tabular_relationship_bundles bundle
        JOIN entity_tabular_contributions source_row
          ON source_row.project_id = :project_id
         AND {source_tenant}
         AND {source_branch}
         AND source_row.mapping_id = :mapping_id
         AND source_row.row_key = bundle.row_key
         AND source_row.entity_id = bundle.source_entity_id
         AND source_row.relationship_id IS NULL
        JOIN tabular_ontology_mappings mapping
          ON mapping.id = bundle.mapping_id
        WHERE bundle.branch_scope_id = ANY({_namespaces(branch_id)})
          AND bundle.mapping_id = :mapping_id
          AND bundle.project_id = :project_id
          AND {_null_safe_equals("bundle.tenant_id", "tenant_id", tenant_id)}
          AND source_row.source_asset_kind = :source_asset_kind
          AND source_row.source_asset_id = :source_asset_id
          AND EXISTS (
                SELECT 1
                FROM unnest(
                    bundle.relationship_ids, bundle.target_entity_ids,
                    bundle.evidence_ids, bundle.mapping_ordinals
                ) AS bundled
          )
        LIMIT 1
    """


def _assertion_sql(tenant_id: uuid.UUID | None, branch_id: uuid.UUID | None) -> str:
    # Assertions carry no mapping_id, so the probe walks the mapping's source
    # rows (ix_entity_tabular_contrib_row) and looks each one up in
    # ix_tabular_rel_assertion_entity_contribution, or the reverse from the
    # assertion PK prefix (branch_scope_id); LIMIT 1 stops at the first hit.
    source_tenant = _null_safe_equals("source_row.tenant_id", "tenant_id", tenant_id)
    source_branch = _owned("source_row", "entity_tabular_contributions", branch_id)
    relationship_tenant = _null_safe_equals("relationship.tenant_id", "tenant_id", tenant_id)
    relationship_branch = _owned("relationship", "entity_relationships", branch_id)
    return f"""
        SELECT 1
        FROM tabular_relationship_assertions compact
        JOIN entity_tabular_contributions source_row
          ON source_row.id = compact.entity_tabular_contribution_id
         AND source_row.project_id = :project_id
         AND {source_tenant}
         AND {source_branch}
         AND source_row.mapping_id = :mapping_id
        JOIN entity_relationships relationship
          ON relationship.id = compact.relationship_id
         AND relationship.project_id = :project_id
         AND {relationship_tenant}
         AND {relationship_branch}
        WHERE compact.branch_scope_id = ANY({_namespaces(branch_id)})
          AND source_row.source_asset_kind = :source_asset_kind
          AND source_row.source_asset_id = :source_asset_id
        LIMIT 1
    """


def relationship_contribution_scope_exists(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    projection_envelope: ProjectionEnvelope,
) -> bool:
    """Return whether a write scope already has relationship evidence.

    Answers the same question as probing ``ontology_relationship_evidence``
    for the scope, evaluated as short-circuited indexed probes of the three
    concrete tables the view is built from. On Main it also counts merged
    member branches' evidence, which the view's exact label match cannot.
    """

    envelope = require_projection_envelope(projection_envelope)
    branch_id = envelope.project_branch_id
    params: dict[str, Any] = {
        "tenant_id": tenant_id,
        "project_id": project_id,
        "project_branch_id": branch_id,
        "source_asset_kind": envelope.source.asset_kind.value,
        "source_asset_id": envelope.source.asset_id,
        "write_scope": envelope.write_scope,
    }
    probes = _physical_contribution_sqls(tenant_id, branch_id)
    # Compact and bundled evidence only exists for a tabular relationship
    # scope; the view emits both with ``write_scope`` derived from the source
    # row's mapping, which is the mapping this scope names.
    mapping_id = tabular_mapping_id_for_relationship_scope(
        envelope.projector_id, envelope.write_scope
    )
    if mapping_id is not None:
        params["mapping_id"] = mapping_id
        # Bundles before assertions: the bundle probe is a pure index prefix
        # lookup, while the assertion probe may walk a mapping's source rows
        # when it has no assertions at all.
        probes.extend([_bundle_sql(tenant_id, branch_id), _assertion_sql(tenant_id, branch_id)])
    return any(session.execute(text(sql), params).first() is not None for sql in probes)


__all__ = ["relationship_contribution_scope_exists"]
