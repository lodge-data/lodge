"""Read-only verification of retained source-defined identifier claims."""

import json
from collections import Counter
from uuid import UUID

from sqlalchemy import text
from sqlmodel import col, select

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.modules.ontology.tabular_mapping.common import _EntityEndpointRef
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    add_source_defined_identifier_claims_for_row,
    compile_tabular_identifier_claim_specs,
)
from backend.modules.ontology.tabular_mapping.identifiers.namespaces import _tenant_or_global_scope

# These fields record the attempt that created/last wrote the claim, not its
# source-derived value. Historical stamps must survive recovery unchanged.
_VOLATILE = frozenset(
    {
        "id",
        "created_at",
        "updated_at",
        "projection_run_id",
        "source_materialization_id",
        "project_branch_id",
    }
)
_MAX_CLAIMS = 10_000
_QUERY = text(f"""
SELECT to_jsonb(i) AS claim, k.key IS NOT NULL AS retained,
       {same_scope_sql("i.project_branch_id", ":branch", left_table="entity_identifier_claims")}
       AS owned
FROM entity_identifier_claims i
LEFT JOIN tabular_materialization_run_keys k
 ON k.run_id=:checkpoint AND k.generation=:generation
 AND k.kind='identifier_claim_id' AND k.key=i.id::text
WHERE i.entity_tabular_contribution_id=ANY(CAST(:contributions AS uuid[]))
 AND i.revoked_at IS NULL
ORDER BY i.id LIMIT :limit
FOR SHARE OF i
""")


def verify_retained_claim_page(
    session, *, page, mapping, table, plan, projection_envelope, check_cancel
):
    """Require an exact multiset of canonical active claims for the retained page.

    No namespace seeding, source reads or claim writes occur. Returned revisions
    are observations to fence across commits, not a baseline certificate. The
    final worker must separately account for every retained claim ledger key.
    """
    check_cancel()
    if len(page.rows) > 2000:
        raise ValueError("Claim verification requires a bounded page")
    for row in page.rows:
        if (
            str(row["run_id"]) != plan["checkpoint_run_id"]
            or str(row["generation"]) != plan["scratch_generation"]
        ):
            raise ValueError("Retained claim page belongs to another checkpoint")
    expected = _expected_claims(
        session,
        rows=page.rows,
        identity_field="identity_filter",
        mapping=mapping,
        table=table,
        projection_envelope=projection_envelope,
        check_cancel=check_cancel,
    )
    if not page.rows:
        return ()
    contributions = [row["contribution_id"] for row in page.rows]
    actual = (
        session.execute(
            _QUERY,
            {
                "checkpoint": UUID(plan["checkpoint_run_id"]),
                "generation": UUID(plan["scratch_generation"]),
                "contributions": contributions,
                "branch": mapping.project_branch_id,
                "limit": _MAX_CLAIMS + 1,
            },
        )
        .mappings()
        .all()
    )
    if len(actual) > _MAX_CLAIMS or any(not row["retained"] or not row["owned"] for row in actual):
        raise ValueError("Active claims exceed or differ from the retained checkpoint")
    return _compare_claims(expected, actual, check_cancel)


def _expected_claims(
    session, *, rows, identity_field, mapping, table, projection_envelope, check_cancel
):
    check_cancel()
    envelope = projection_envelope
    if (
        len(rows) > 2000
        or (envelope.project_id, envelope.tenant_id, envelope.project_branch_id)
        != (mapping.project_id, mapping.tenant_id, mapping.project_branch_id)
        or envelope.source.asset_kind.value != "datatable"
        or envelope.source.asset_id != table.id
    ):
        raise ValueError("Claim verification requires a bounded page in the mapping scope")
    if not rows:
        return []
    specs = compile_tabular_identifier_claim_specs(mapping.mapping_config or {})
    if len(specs) > 64:
        raise ValueError("Recovery claim specifications exceed the page budget")
    namespaces = _existing_namespaces(session, specs, mapping.tenant_id)
    contributions = [row["contribution_id"] for row in rows]
    if len(set(contributions)) != len(contributions):
        raise ValueError("Retained page repeats a contribution")
    if not specs:
        return []
    expected = []
    for row in rows:
        check_cancel()
        count = sum(
            len(value) if isinstance(value, list) else 1
            for spec in specs
            for value in [row["payload"].get(spec.column)]
        )
        if len(expected) + count > _MAX_CLAIMS:
            raise ValueError("Recovery claim values exceed the page budget")
        add_source_defined_identifier_claims_for_row(
            session,
            specs=specs,
            namespaces=namespaces,
            row=row["payload"],
            entity=_EntityEndpointRef(
                id=row["entity_id"],
                project_id=mapping.project_id,
                tenant_id=mapping.tenant_id,
                entity_type=mapping.mapping_config["entity_type"],
            ),
            contribution={
                "id": row["contribution_id"],
                "mapping_id": mapping.id,
                "row_key": row["row_key"],
                "identity_values": row[identity_field],
                "source_transaction_id": table.live_transaction_id,
            },
            projection_envelope=envelope,
            pending_values=expected,
        )
    return expected


def _compare_claims(expected, actual, check_cancel):
    # Compare exactly the fields emitted by the normal claim compiler, preserving
    # duplicate multiplicity. A set comparison would silently accept extra claims.
    fields = (
        (set(expected[0]) | {"ontology_entity_contribution_id", "revoked_by"}) - _VOLATILE
        if expected
        else set()
    )
    if Counter(_canonical(value, fields) for value in expected) != Counter(
        _canonical(row["claim"], fields) for row in actual
    ):
        raise ValueError("Current identifier claims differ from retained source values")
    check_cancel()
    return tuple((row["claim"]["id"], row["claim"]["updated_at"]) for row in actual)


def _existing_namespaces(session, specs, tenant_id):
    if not specs:
        return {}
    rows = session.exec(
        _tenant_or_global_scope(
            select(IdentityNamespace)
            .where(
                col(IdentityNamespace.name).in_({spec.namespace_name for spec in specs}),
                col(IdentityNamespace.active).is_(True),
            )
            .with_for_update(read=True)
            .execution_options(populate_existing=True),
            tenant_id,
        )
    ).all()
    result = {}
    for row in rows:
        current = result.get(row.name)
        if current is None or (current.tenant_id is None and row.tenant_id is not None):
            result[row.name] = row
    if any(not spec.inferred and spec.namespace_name not in result for spec in specs):
        raise ValueError("Retained claim namespace is missing or inactive")
    return result


def _canonical(value, fields):
    stable = {key: value.get(key) for key in fields}
    if "confidence" in stable and stable["confidence"] is not None:
        stable["confidence"] = float(stable["confidence"])
    return json.dumps(
        stable,
        default=str,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


_CURRENT_QUERY = text(f"""
SELECT to_jsonb(i) AS claim,
       {same_scope_sql("i.project_branch_id", ":branch", left_table="entity_identifier_claims")}
       AS owned
FROM entity_identifier_claims i
WHERE i.entity_tabular_contribution_id=ANY(CAST(:contributions AS uuid[]))
 AND i.revoked_at IS NULL
ORDER BY i.id LIMIT :limit
FOR SHARE OF i
""")


def verify_current_claim_bindings(
    session, *, rows, mapping, table, projection_envelope, check_cancel
):
    """Compare claims for freshly bound source rows, independent of old checkpoint keys.

    Caller first locks and verifies current contribution bindings, and separately
    proves complete mapping coverage. Returned revisions must be fenced before
    baseline publication. Active duplicate and out-of-scope claims fail closed.
    """
    expected = _expected_claims(
        session,
        rows=rows,
        identity_field="identity_values",
        mapping=mapping,
        table=table,
        projection_envelope=projection_envelope,
        check_cancel=check_cancel,
    )
    if not rows:
        return ()
    actual = (
        session.execute(
            _CURRENT_QUERY,
            {
                "contributions": [row["contribution_id"] for row in rows],
                "branch": mapping.project_branch_id,
                "limit": _MAX_CLAIMS + 1,
            },
        )
        .mappings()
        .all()
    )
    if len(actual) > _MAX_CLAIMS or any(not row["owned"] for row in actual):
        raise ValueError("Current claims exceed or differ from the source binding scope")
    return _compare_claims(expected, actual, check_cancel)
