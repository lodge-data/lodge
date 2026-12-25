"""Entity pages keep complete revision visibility through cache pruning."""

from datetime import datetime, timezone

import pytest
from sqlalchemy import event, select, text

import backend.modules.ontology.identity_resolution as ir
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.knowledge.ontology_property_values import (
    PROPERTY_VALUE_TARGET_ENTITY,
    OntologyPropertyValue,
)
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.modules.ontology.entity_ordering import parse_entity_order
from backend.modules.ontology.entity_visibility import entity_visibility
from backend.modules.ontology.property_filters import PropertyFilter
from tests.unit.ontology.test_identity_resolution_revision_activation import _merge_pairs

pytestmark = pytest.mark.integration


def _plan_nodes(node):
    yield node
    for child in node.get("Plans", []):
        yield from _plan_nodes(child)


def _branch_change_reads(plan):
    return [
        node for node in _plan_nodes(plan) if node.get("Relation Name") == "project_branch_changes"
    ]


@pytest.mark.parametrize("store_state", ["present", "missing", "pruned_before_page"])
def test_bounded_membership_reads_preserve_pages_and_totals(
    db_session, project, monkeypatch, store_state
):
    revision, winners, retired = _merge_pairs(db_session, project, pairs=3)
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    # Exercise the membership guard itself, not the separate archive filter.
    for member in retired:
        member.archived_at = None
        db_session.add(member)
    db_session.commit()
    execute = db_session.execute

    def prune():
        execute(
            text("DELETE FROM entity_graph_effective_membership_completions WHERE revision_id=:id"),
            {"id": revision.id},
        )
        execute(
            text("DELETE FROM entity_graph_effective_memberships WHERE revision_id=:id"),
            {"id": revision.id},
        )

    if store_state == "missing":
        prune()
    visibility = entity_visibility(db_session, project_id=project.id, tenant_id=project.tenant_id)
    captured = []

    def intercepted(statement, *args, **kwargs):
        if "AND NOT CASE WHEN EXISTS" in str(statement):
            captured.append(str(statement))
            if store_state == "pruned_before_page":
                prune()
        return execute(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "execute", intercepted)
    order = parse_entity_order("name", definitions_by_name={})
    first = visibility.page(order=order, limit=2)
    second = visibility.page(order=order, cursor_entity_id=first[-1].entity_id, limit=2)
    ids = [row.entity_id for row in first + second]
    assert len(ids) == len(set(ids)) == 3
    assert set(ids) == {winner.id for winner in winners}
    assert not set(ids).intersection(member.id for member in retired)
    assert visibility.count() == 3
    assert captured
    assert all("membership.member_entity_id = entity_row.id" in sql for sql in captured)
    assert all("OFFSET 0" in sql for sql in captured)


def test_certified_empty_membership_set_skips_per_entity_and_recursive_reads(db_session, project):
    now = datetime.now(timezone.utc)
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="test_person",
            canonical_name=f"Visible person {index}",
            aliases=[],
            properties={},
            mention_count=1,
            source_documents=[],
            created_at=now,
            updated_at=now,
        )
        for index in range(3)
    ]
    db_session.add_all(entities)
    baseline = ir.ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=baseline.revision_number + 1,
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=baseline.id,
        source_kind="test",
        metadata_json={},
    )
    db_session.add(revision)
    db_session.commit()
    ir.activate_entity_graph_revision(
        db_session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    marker = db_session.execute(
        text(
            """
            SELECT membership_count
            FROM entity_graph_effective_membership_completions
            WHERE revision_id = :revision_id
            """
        ),
        {"revision_id": revision.id},
    ).scalar_one()
    assert marker == 0

    statements = []
    connection = db_session.connection()

    def record(_conn, _cursor, statement, parameters, _context, _many):
        if "AND NOT CASE WHEN EXISTS" in statement:
            statements.append((statement, parameters))

    event.listen(connection, "before_cursor_execute", record)
    try:
        visibility = entity_visibility(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        page = visibility.page(
            order=parse_entity_order("name", definitions_by_name={}),
            limit=100,
        )
    finally:
        event.remove(connection, "before_cursor_execute", record)

    assert {entity.id for entity in entities}.issubset({row.entity_id for row in page})
    assert len(statements) == 1
    statement, parameters = statements[0]
    plan = connection.exec_driver_sql(
        "EXPLAIN (ANALYZE, FORMAT JSON) " + statement,
        parameters,
    ).scalar_one()[0]["Plan"]
    nodes = list(_plan_nodes(plan))
    persisted_membership_reads = [
        node for node in nodes if node.get("Relation Name") == "entity_graph_effective_memberships"
    ]
    recursive_reads = [node for node in nodes if node.get("Node Type") == "Recursive Union"]
    assert persisted_membership_reads
    assert recursive_reads
    assert all(node.get("Actual Loops", 0) == 0 for node in persisted_membership_reads)
    assert all(node.get("Actual Loops", 0) == 0 for node in recursive_reads)


@pytest.mark.parametrize("store_state", ["present", "missing"])
def test_large_explicit_cohort_materializes_membership_once(db_session, project, store_state):
    revision, winners, retired = _merge_pairs(db_session, project, pairs=3)
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    now = datetime.now(timezone.utc)
    visible = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="test_person",
            canonical_name=f"Visible cohort person {index}",
            aliases=[],
            properties={},
            mention_count=1,
            source_documents=[],
            created_at=now,
            updated_at=now,
        )
        for index in range(513)
    ]
    db_session.add_all(visible)
    db_session.commit()
    for member in retired:
        member.archived_at = None
        db_session.add(member)
    db_session.commit()
    if store_state == "missing":
        db_session.execute(
            text("DELETE FROM entity_graph_effective_membership_completions WHERE revision_id=:id"),
            {"id": revision.id},
        )
        db_session.execute(
            text("DELETE FROM entity_graph_effective_memberships WHERE revision_id=:id"),
            {"id": revision.id},
        )

    statements = []
    connection = db_session.connection()

    def record(_conn, _cursor, statement, parameters, _context, _many):
        if "LEFT JOIN effective_revision_memberships membership" in statement:
            statements.append((statement, parameters))

    event.listen(connection, "before_cursor_execute", record)
    try:
        requested_ids = [entity.id for entity in [*visible, *winners, *retired]]
        visibility = entity_visibility(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=requested_ids,
        )
        page = visibility.page(
            order=parse_entity_order("name", definitions_by_name={}),
            limit=len(requested_ids),
        )
    finally:
        event.remove(connection, "before_cursor_execute", record)

    assert {row.entity_id for row in page} == {entity.id for entity in [*visible, *winners]}
    assert len(statements) == 1
    statement, parameters = statements[0]
    assert "effective_revision_memberships AS MATERIALIZED" in statement
    assert "ranked.member_entity_id = ANY(CAST(%(entity_ids)s AS uuid[]))" in statement
    assert "persisted.member_entity_id = ANY(CAST(%(entity_ids)s AS uuid[]))" in statement
    plan = connection.exec_driver_sql(
        "EXPLAIN (ANALYZE, FORMAT JSON) " + statement,
        parameters,
    ).scalar_one()[0]["Plan"]
    nodes = list(_plan_nodes(plan))
    persisted_membership_reads = [
        node for node in nodes if node.get("Relation Name") == "entity_graph_effective_memberships"
    ]
    delta_membership_reads = [
        node for node in nodes if node.get("Relation Name") == "entity_graph_revision_memberships"
    ]
    recursive_reads = [node for node in nodes if node.get("Node Type") == "Recursive Union"]
    assert persisted_membership_reads
    assert delta_membership_reads
    assert recursive_reads
    assert all(node.get("Actual Loops", 0) <= 1 for node in persisted_membership_reads)
    assert all(node.get("Actual Loops", 0) <= 1 for node in delta_membership_reads)
    expected_recursive_loops = 0 if store_state == "present" else 1
    assert all(node.get("Actual Loops", 0) == expected_recursive_loops for node in recursive_reads)


def test_large_explicit_cohort_plans_property_filter_once(db_session, project):
    revision, winners, retired = _merge_pairs(db_session, project, pairs=3)
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    now = datetime.now(timezone.utc)
    visible = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="test_person",
            canonical_name=f"Property cohort person {index}",
            aliases=[],
            properties={"gender": "MALE" if index % 2 == 0 else "FEMALE"},
            mention_count=1,
            source_documents=[],
            created_at=now,
            updated_at=now,
        )
        for index in range(513)
    ]
    db_session.add_all(visible)
    db_session.flush()
    requested = [*visible, *winners, *retired]
    male_ids = {entity.id for entity in visible[::2]} | {entity.id for entity in winners}
    db_session.add_all(
        [
            OntologyPropertyValue(
                tenant_id=project.tenant_id,
                project_id=project.id,
                target_kind=PROPERTY_VALUE_TARGET_ENTITY,
                entity_id=entity.id,
                property_name="gender",
                value_type="string",
                raw_text="MALE" if entity.id in male_ids else "FEMALE",
                value_text="MALE" if entity.id in male_ids else "FEMALE",
            )
            for entity in requested
        ]
    )
    for member in retired:
        member.archived_at = None
        db_session.add(member)
    db_session.commit()

    statements = []
    connection = db_session.connection()

    def record(_conn, _cursor, statement, parameters, _context, _many):
        if "ontology_property_values property_value_0" in statement:
            statements.append((statement, parameters))

    event.listen(connection, "before_cursor_execute", record)
    try:
        visibility = entity_visibility(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[entity.id for entity in requested],
            property_filters=[PropertyFilter(key="gender", op="in", values=["MALE"])],
            correlated_property_filters=True,
        )
        page = visibility.page(
            order=parse_entity_order("name", definitions_by_name={}),
            limit=len(requested),
        )
    finally:
        event.remove(connection, "before_cursor_execute", record)

    assert {row.entity_id for row in page} == male_ids
    assert len(statements) == 1
    statement, parameters = statements[0]
    assert "OFFSET 0" not in statement
    plan = connection.exec_driver_sql(
        "EXPLAIN (ANALYZE, FORMAT JSON) " + statement,
        parameters,
    ).scalar_one()[0]["Plan"]
    property_reads = [
        node
        for node in _plan_nodes(plan)
        if node.get("Relation Name") == "ontology_property_values"
    ]
    assert property_reads
    assert all(node.get("Actual Loops", 0) <= 1 for node in property_reads), [
        {
            "node": node.get("Node Type"),
            "index": node.get("Index Name"),
            "loops": node.get("Actual Loops"),
            "rows": node.get("Actual Rows"),
        }
        for node in property_reads
    ]

    female_page = entity_visibility(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=[entity.id for entity in requested],
        property_filters=[PropertyFilter(key="gender", op="not_in", values=["MALE"])],
        correlated_property_filters=True,
    ).page(order=parse_entity_order("name", definitions_by_name={}), limit=len(requested))
    assert {row.entity_id for row in female_page} == {entity.id for entity in visible[1::2]}

    combined_page = entity_visibility(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=[entity.id for entity in requested],
        property_filters=[
            PropertyFilter(key="gender", op="in", values=["MALE"]),
            PropertyFilter(key="gender", op="not_in", values=["FEMALE"]),
        ],
        correlated_property_filters=True,
    ).page(order=parse_entity_order("name", definitions_by_name={}), limit=len(requested))
    assert {row.entity_id for row in combined_page} == male_ids


def test_large_explicit_branch_scope_reads_change_ledger_once(db_session, project):
    now = datetime.now(timezone.utc)
    inherited = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="test_person",
            canonical_name=f"Inherited person {index:04d}",
            aliases=[],
            properties={},
            mention_count=1,
            source_documents=[],
            created_at=now,
            updated_at=now,
        )
        for index in range(513)
    ]
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Large visibility overlay",
    )
    db_session.add_all([*inherited, branch])
    db_session.flush()
    db_session.add_all(
        [
            OntologyPropertyValue(
                tenant_id=project.tenant_id,
                project_id=project.id,
                target_kind=PROPERTY_VALUE_TARGET_ENTITY,
                entity_id=entity.id,
                property_name="gender",
                value_type="string",
                raw_text="MALE",
                value_text="MALE",
            )
            for entity in inherited
        ]
    )
    db_session.commit()
    with selected_branch_scope(branch.id):
        replacement = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="test_person",
            canonical_name="Branch replacement",
            aliases=[],
            properties={},
            mention_count=1,
            source_documents=[],
            created_at=now,
            updated_at=now,
        )
        db_session.add(replacement)
        db_session.flush()
        change = db_session.execute(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_kind == "entity",
                ProjectBranchChange.resource_id == replacement.id,
            )
        ).scalar_one()
        change.logical_resource_id = inherited[0].id
        change.change_type = "updated"
        replacement_id = replacement.id
        db_session.add(
            OntologyPropertyValue(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                target_kind=PROPERTY_VALUE_TARGET_ENTITY,
                entity_id=replacement.id,
                property_name="gender",
                value_type="string",
                raw_text="MALE",
                value_text="MALE",
            )
        )
        db_session.commit()
    requested = [entity.id for entity in inherited] + [replacement_id]

    captured = []
    connection = db_session.connection()

    def record(_conn, _cursor, statement, parameters, _context, _many):
        if "branch_entity_changes AS MATERIALIZED" in statement:
            captured.append((statement, parameters))

    event.listen(connection, "before_cursor_execute", record)
    try:
        with selected_branch_scope(branch.id):
            page = entity_visibility(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_ids=requested,
                property_filters=[PropertyFilter(key="gender", op="in", values=["MALE"])],
                correlated_property_filters=True,
            ).page(order=parse_entity_order("name", definitions_by_name={}), limit=len(requested))
    finally:
        event.remove(connection, "before_cursor_execute", record)

    visible_ids = {row.entity_id for row in page}
    assert replacement_id in visible_ids
    assert inherited[0].id not in visible_ids
    assert visible_ids == set(requested) - {inherited[0].id}
    assert len(captured) == 1
    statement, parameters = captured[0]
    plan = connection.exec_driver_sql(
        "EXPLAIN (ANALYZE, FORMAT JSON) " + statement,
        parameters,
    ).scalar_one()[0]["Plan"]
    branch_reads = _branch_change_reads(plan)
    # Resource and logical identities use their separate covering indexes;
    # joining each column independently avoids the large-array OR plan.
    assert 1 <= len(branch_reads) <= 2
    assert all(node.get("Actual Loops", 0) <= 1 for node in branch_reads), [
        {
            "node": node.get("Node Type"),
            "index": node.get("Index Name"),
            "loops": node.get("Actual Loops"),
            "rows": node.get("Actual Rows"),
        }
        for node in branch_reads
    ]


def _standalone_again_revision(db_session, project):
    """A keeper with a merged member, and a third entity whose only effective
    membership row names itself: the merge that once absorbed it was split, so
    it stands alone again and must stay visible."""

    now = datetime.now(timezone.utc)

    def entity(name: str) -> Entity:
        return Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="test_team",
            canonical_name=name,
            aliases=[],
            properties={},
            mention_count=1,
            source_documents=[],
            created_at=now,
            updated_at=now,
        )

    keeper, merged, standalone = entity("Keeper"), entity("Merged"), entity("Standalone")
    db_session.add_all([keeper, merged, standalone])
    baseline = ir.ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=baseline.revision_number + 1,
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=baseline.id,
        source_kind="test",
        metadata_json={},
    )
    db_session.add(revision)
    db_session.flush()
    db_session.add_all(
        [
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical.id,
                member_entity_id=member.id,
                membership_status="merged",
            )
            for canonical, member in ((keeper, merged), (standalone, standalone))
        ]
    )
    db_session.commit()
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    return revision, keeper, merged, standalone


@pytest.mark.parametrize("store_state", ["present", "missing"])
@pytest.mark.parametrize("scope", ["page", "explicit_cohort"])
def test_an_entity_whose_membership_names_itself_stays_visible(
    db_session, project, store_state, scope
):
    revision, keeper, merged, standalone = _standalone_again_revision(db_session, project)
    persisted_self_rows = db_session.execute(
        text(
            """
            SELECT count(*) FROM entity_graph_effective_memberships
            WHERE revision_id = :id AND canonical_entity_id = member_entity_id
            """
        ),
        {"id": revision.id},
    ).scalar_one()
    assert persisted_self_rows == 1, "the persisted store holds the self-override superset"
    if store_state == "missing":
        db_session.execute(
            text("DELETE FROM entity_graph_effective_membership_completions WHERE revision_id=:id"),
            {"id": revision.id},
        )
        db_session.execute(
            text("DELETE FROM entity_graph_effective_memberships WHERE revision_id=:id"),
            {"id": revision.id},
        )
        db_session.commit()

    expected = {keeper.id, standalone.id}
    entity_ids = None
    if scope == "explicit_cohort":
        now = datetime.now(timezone.utc)
        filler = [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="test_team",
                canonical_name=f"Filler {index}",
                aliases=[],
                properties={},
                mention_count=1,
                source_documents=[],
                created_at=now,
                updated_at=now,
            )
            for index in range(513)
        ]
        db_session.add_all(filler)
        db_session.commit()
        expected |= {entity.id for entity in filler}
        entity_ids = [keeper.id, merged.id, standalone.id, *(entity.id for entity in filler)]

    visibility = entity_visibility(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=entity_ids,
    )
    page = visibility.page(
        order=parse_entity_order("name", definitions_by_name={}),
        limit=len(expected) + 1,
    )
    visible = {row.entity_id for row in page}
    assert standalone.id in visible
    assert merged.id not in visible
    assert visible == expected
    assert visibility.count() == len(expected)
