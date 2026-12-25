"""Compare current and retained output streams through their existing indexes."""

import heapq
from uuid import UUID

from sqlalchemy import text

from backend.core.ontology.branch_visibility import (
    branch_owned_sql,
    main_owned_sql,
    owner_of,
    same_scope_sql,
)
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.output_repair_plan import require_scope


def _scope(table, tenant_id):
    tenant = "c.tenant_id IS NULL" if tenant_id is None else "c.tenant_id=:tenant"
    return (
        "c.project_id=:project AND "
        + tenant
        + " AND "
        + same_scope_sql("c.project_branch_id", ":branch", left_table=table)
    )


def verify_current_output_coverage(
    session,
    *,
    mapping,
    table,
    plan,
    expected_counts,
    check_cancel,
    progress_callback,
    page_size=2000,
    source_proof=None,
):
    """Require a bijection after the retained value verifiers supply exact counts.

    A source proof supplies independently verified IDs when old scratch was
    reclaimed. It must pass its own complete-source coverage check first.
    Sorted index streams avoid millions of random membership lookups. No hashes,
    output writes or commits are used. The worker owns lease and final revision
    fences. A retry restarts the scan: new UUIDs can precede a saved output cursor.
    """
    if (
        type(page_size) is not int
        or not 1 <= page_size <= 2000
        or set(expected_counts) != {"entities", "relationships", "claims"}
        or any(type(value) is not int or value < 0 for value in expected_counts.values())
        or not callable(check_cancel)
        or not callable(progress_callback)
    ):
        raise ValueError("Output coverage requires exact counts and bounded cancellable pages")
    if source_proof is not None:
        source_proof.verify_source_coverage(expected_counts["entities"])
    params = dict(
        project=mapping.project_id,
        tenant=mapping.tenant_id,
        branch=mapping.project_branch_id,
        mapping=mapping.id,
        mapping_text=str(mapping.id),
        table=table.id,
        projector=f"tabular_relationship_join:{mapping.id}",
        checkpoint=UUID(plan["checkpoint_run_id"]),
        generation=UUID(plan["scratch_generation"]),
        limit=page_size,
    )
    original_scope = (mapping.project_id, mapping.tenant_id, mapping.project_branch_id, table.id)

    def require_inputs():
        check_cancel()
        session.refresh(mapping)
        session.refresh(table)
        require_scope(mapping, table)
        if (
            original_scope
            != (mapping.project_id, mapping.tenant_id, mapping.project_branch_id, table.id)
            or plan["mapping_fingerprint"] != mapping_content_fingerprint(mapping)
            or plan["source_transaction_id"] != str(table.live_transaction_id)
            or plan["schema_fingerprint"] != mapping.schema_fingerprint
        ):
            raise ValueError("Recovery coverage inputs changed during verification")

    require_inputs()
    scope = _scope("entity_tabular_contributions", mapping.tenant_id)
    current_entities = text(f"""
        SELECT c.row_key, c.id, c.entity_id FROM entity_tabular_contributions c
        WHERE {scope} AND c.mapping_id=:mapping AND c.entity_id IS NOT NULL
          AND c.relationship_id IS NULL
          AND (:row_key IS NULL OR (c.row_key,c.id)>(:row_key,CAST(:id AS uuid)))
        ORDER BY c.row_key,c.id LIMIT :limit
    """)
    retained_entities = text("""
        SELECT l.row_key, l.contribution_id AS id, l.entity_id
        FROM tabular_materialization_run_entities l
        WHERE l.run_id=:checkpoint AND l.generation=:generation
          AND (:row_key IS NULL OR (l.row_key,l.contribution_id)>(:row_key,CAST(:id AS uuid)))
        ORDER BY l.row_key,l.contribution_id LIMIT :limit
    """)
    counts = {}
    counts["entities"] = _compare(
        "entities",
        _pages(session, current_entities, params, ("row_key", "id"), require_inputs),
        (
            source_proof.coverage("entities")
            if source_proof is not None
            else _pages(session, retained_entities, params, ("row_key", "id"), require_inputs)
        ),
        expected_counts,
        progress_callback,
        page_size,
    )
    scope = _scope("ontology_relationship_contributions", mapping.tenant_id)
    evidence_scope = f"""{scope} AND c.projector_id=:projector AND c.write_scope=:projector
        AND c.source_asset_kind='datatable' AND c.source_asset_id=:table AND c.status='active'"""
    unbound = session.execute(
        text(f"""
        SELECT c.id FROM ontology_relationship_contributions c
        WHERE {evidence_scope} AND c.relationship_id IS NULL LIMIT 1
    """),
        params,
    ).first()
    if unbound is not None:
        raise ValueError(
            f"Current relationships output is outside retained checkpoint: {unbound[0]}"
        )
    current_relationships = text(f"""
        SELECT c.relationship_id AS id FROM ontology_relationship_contributions c
        WHERE {evidence_scope} AND c.relationship_id IS NOT NULL
          AND (CAST(:id AS uuid) IS NULL OR c.relationship_id>CAST(:id AS uuid))
        ORDER BY c.relationship_id LIMIT :limit
    """)
    # One extra row catches duplicates straddling a page boundary before advancing
    # a relationship-id cursor. The retained graph verifier also requires one
    # active evidence row for each edge; this reverse scan covers extra edges.
    counts["relationships"] = _compare(
        "relationships",
        _pages(
            session, current_relationships, params, ("id",), require_inputs, unique_boundary=True
        ),
        (
            source_proof.coverage("relationships")
            if source_proof is not None
            else _retained_keys(session, params, "relationship_id", require_inputs)
        ),
        expected_counts,
        progress_callback,
        page_size,
    )
    progress_callback("recovery.coverage.claims", 0, expected_counts["claims"])
    counts["claims"] = _compare(
        "claims",
        _claim_stream(session, mapping, params, require_inputs),
        (
            source_proof.coverage("claims")
            if source_proof is not None
            else _retained_keys(session, params, "identifier_claim_id", require_inputs)
        ),
        expected_counts,
        progress_callback,
        page_size,
    )
    require_inputs()
    return counts


def _pages(session, query, params, cursor_fields, check, *, unique_boundary=False):
    cursor = {field: None for field in cursor_fields}
    while True:
        check()
        rows = (
            session.execute(
                query, {**params, **cursor, "limit": params["limit"] + int(unique_boundary)}
            )
            .mappings()
            .all()
        )
        if unique_boundary and any(rows[i]["id"] == rows[i - 1]["id"] for i in range(1, len(rows))):
            raise ValueError(
                "Current relationships output count exceeds verified retained coverage"
            )
        page = rows[: params["limit"]] if unique_boundary else rows
        for row in page:
            yield tuple(str(value) if isinstance(value, UUID) else value for value in row.values())
        if len(rows) < params["limit"] + int(unique_boundary):
            return
        cursor = {field: page[-1][field] for field in cursor_fields}


def _retained_keys(session, params, kind, check):
    query = text("""
        SELECT k.key FROM tabular_materialization_run_keys k
        WHERE k.run_id=:checkpoint AND k.generation=:generation AND k.kind=:kind
          AND (:key IS NULL OR k.key>:key)
        ORDER BY k.key LIMIT :limit
    """)
    return _pages(session, query, {**params, "kind": kind}, ("key",), check)


def _claim_stream(session, mapping, params, check):
    tenant = "c.tenant_id IS NULL" if mapping.tenant_id is None else "c.tenant_id=:tenant"
    owner = owner_of(mapping, session=session)
    if owner is not None:
        branches = [owner]
    else:
        branches = [
            None,
            *session.execute(
                text("""
            SELECT branch_id FROM project_main_members
            WHERE project_id=:project AND state='member' ORDER BY branch_id LIMIT 64
        """),
                params,
            )
            .scalars()
            .all(),
        ]
    if len(branches) > 64:
        raise ValueError("Claim coverage exceeds the physical namespace memory bound")
    # The cleanup index orders by branch, entity type, mapping and claim id. Read
    # each physical namespace through that prefix, then merge its bounded ID
    # streams. Check other types explicitly so the index predicate cannot hide
    # a malformed claim attributed to this mapping.
    streams = []
    for branch in branches:
        # Membership was expanded above: each stream selects one physical label.
        # Omit a layered table here to keep the NULL stream disjoint from members.
        branch_clause = (
            main_owned_sql("c")
            if branch is None
            else branch_owned_sql("c", param="physical_branch")
        )
        scope = f"""c.project_id=:project AND {tenant} AND {branch_clause}
            AND c.metadata_json->>'mapping_id'=:mapping_text
            AND c.metadata_json->>'source' IN (
              'tabular_mapping.identity_resolution','tabular_mapping.identity_resolution.backfill')
            AND c.revoked_at IS NULL"""
        values = {
            **params,
            "physical_branch": branch,
            "entity_type": mapping.mapping_config["entity_type"],
        }
        check()
        unexpected = session.execute(
            text(f"""
            SELECT c.id FROM entity_identifier_claims c
            WHERE {scope} AND c.entity_type_name<>:entity_type LIMIT 1
        """),
            values,
        ).first()
        if unexpected is not None:
            raise ValueError(
                f"Current claims output is outside retained checkpoint: {unexpected[0]}"
            )
        query = text(f"""
            SELECT c.id FROM entity_identifier_claims c
            WHERE {scope} AND c.entity_type_name=:entity_type
              AND (CAST(:id AS uuid) IS NULL OR c.id>CAST(:id AS uuid))
            ORDER BY c.id LIMIT :limit
        """)
        streams.append(_pages(session, query, values, ("id",), check))
    return heapq.merge(*streams)


def _compare(kind, current, retained, expected_counts, progress_callback, page_size):
    sentinel = object()
    count = 0
    while True:
        actual, expected = next(current, sentinel), next(retained, sentinel)
        if actual is sentinel and expected is sentinel:
            break
        if actual is sentinel:
            raise ValueError(
                f"Current {kind} output is missing from retained coverage: {expected!r}"
            )
        if actual != expected:
            raise ValueError(f"Current {kind} output is outside retained checkpoint: {actual!r}")
        count += 1
        if count > expected_counts[kind]:
            raise ValueError(f"Current {kind} output count exceeds verified retained coverage")
        if count % page_size == 0:
            progress_callback(f"recovery.coverage.{kind}", count, expected_counts[kind])
    progress_callback(f"recovery.coverage.{kind}", count, expected_counts[kind])
    if count != expected_counts[kind]:
        raise ValueError(f"Current {kind} outputs are missing from verified retained coverage")
    return count
