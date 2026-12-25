from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.db.owner_operations import analyze_table
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_run, create_operation_type

pytestmark = pytest.mark.integration


@contextmanager
def _statement_capture(engine: Engine) -> Iterator[list[str]]:
    statements: list[str] = []

    def _capture(conn, cursor, statement, parameters, context, executemany) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _capture)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", _capture)


def test_operational_runtime_batches_state_actions_and_world_links(
    admin_client: TestClient,
    db_session: Session,
    engine: Engine,
    project: Project,
    admin_user,
) -> None:
    db_session.add_all(
        [
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="message_packet",
                display_name="Message packet",
                stratum=STRATUM_OPERATIONAL,
                operational_config={
                    "enabled": True,
                    "initial_state": "drafting",
                    "states": [
                        {"name": "drafting", "display_name": "Drafting"},
                        {"name": "awaiting_approval", "display_name": "Awaiting approval"},
                    ],
                },
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="person",
                display_name="Person",
                stratum=STRATUM_WORLD,
            ),
        ]
    )
    person = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada Lovelace",
        properties={"title": "Director"},
    )
    packet = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="message_packet",
        canonical_name="Ada outreach",
        properties={"subject": "Introduction"},
    )
    db_session.add_all([person, packet])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=packet.id,
        to_entity_id=person.id,
        relationship_type="packet_for_person",
    )
    db_session.add(relationship)
    extra_packets: list[Entity] = []
    extra_people: list[Entity] = []
    for index in range(24):
        extra_people.append(
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="person",
                canonical_name=f"Person {index:02d}",
            )
        )
        extra_packets.append(
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="message_packet",
                canonical_name=f"Packet {index:02d}",
            )
        )
    db_session.add_all([*extra_people, *extra_packets])
    db_session.flush()
    db_session.add_all(
        [
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=extra_packet.id,
                to_entity_id=extra_person.id,
                relationship_type="packet_for_person",
            )
            for extra_packet, extra_person in zip(extra_packets, extra_people, strict=True)
        ]
    )
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="approve_message",
        display_name="Approve message",
        target_entity_type="message_packet",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=packet,
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    with _statement_capture(engine) as statements:
        response = admin_client.get(
            "/api/ontology/operational-runtime",
            params={"project_id": str(project.id), "limit": 50, "offset": 0},
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 25
    assert body["limit"] == 50
    assert body["offset"] == 0
    assert body["has_more"] is False
    assert body["next_offset"] is None
    assert len(body["objects"]) == 25
    assert len(statements) <= 30, "operational projection must not issue per-row reads"
    item = next(row for row in body["objects"] if row["id"] == str(packet.id))
    assert item["id"] == str(packet.id)
    assert item["state"] == "drafting"
    assert item["open_operation_count"] == 1
    assert item["pending_approval_count"] == 1
    assert item["latest_operation"]["id"] == str(run.id)
    assert item["related_entity_count"] == 1
    assert item["related_entities"] == [
        {
            "relationship_id": str(relationship.id),
            "relationship_type": "packet_for_person",
            "direction": "outgoing",
            "entity_id": str(person.id),
            "entity_type": "person",
            "entity_type_display_name": "Person",
            "entity_type_icon": None,
            "entity_stratum": "world",
            "canonical_name": "Ada Lovelace",
            "avatar_url": None,
            "relationship_properties": {},
        }
    ]


def _scanned_rows(plan: dict, table: str) -> int:
    """Rows a plan read from ``table``: returned plus filtered away, over all loops."""

    total = 0
    if plan.get("Relation Name") == table:
        loops = int(plan.get("Actual Loops") or 1)
        total += loops * int(plan.get("Actual Rows") or 0)
        total += loops * int(plan.get("Rows Removed by Filter") or 0)
        total += loops * int(plan.get("Rows Removed by Index Recheck") or 0)
    for child in plan.get("Plans") or ():
        total += _scanned_rows(child, table)
    return total


def test_operational_runtime_reads_are_bounded_by_the_requested_page(
    admin_client: TestClient,
    db_session: Session,
    engine: Engine,
    project: Project,
    admin_user,
) -> None:
    """Unrelated world entities and other projects' revision deltas are never scanned.

    A project whose active graph revision has no persisted membership set falls
    back to walking revision deltas. That walk used to plan a sequential scan of
    every project's deltas (and did it three times per request), so a queue of
    a few objects took many seconds on a large database.
    """

    import uuid as uuid_module

    from backend.models.knowledge.identity_resolution import (
        GRAPH_REVISION_ACTIVE,
        GRAPH_REVISION_INACTIVE,
        EntityGraphRevision,
    )

    db_session.add_all(
        [
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="shelf_check",
                display_name="Shelf check",
                stratum=STRATUM_OPERATIONAL,
                operational_config={
                    "enabled": True,
                    "initial_state": "open",
                    "states": [{"name": "open", "display_name": "Open"}],
                },
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="demand_forecast",
                display_name="Demand forecast",
                stratum=STRATUM_WORLD,
            ),
        ]
    )
    checks = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="shelf_check",
            canonical_name=f"Shelf check {index}",
        )
        for index in range(8)
    ]
    db_session.add_all(checks)
    revision = EntityGraphRevision(
        id=uuid_module.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
    )
    db_session.add(revision)
    other_project = Project(
        id=uuid_module.uuid4(),
        tenant_id=project.tenant_id,
        name="Unrelated project",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.flush()
    # Deltas are spread across many revisions and wide snapshots, in no order,
    # which is how a shared production table looks to the planner.
    other_revisions = [
        EntityGraphRevision(
            id=uuid_module.uuid4(),
            tenant_id=project.tenant_id,
            project_id=other_project.id,
            revision_number=number,
            status=GRAPH_REVISION_INACTIVE,
        )
        for number in range(1, 5)
    ]
    db_session.add_all(other_revisions)
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.flush()

    unrelated = 20_000
    common = {"tenant_id": project.tenant_id}
    db_session.execute(
        text(
            """
            INSERT INTO entities (
                id, tenant_id, project_id, entity_type, canonical_name, aliases,
                properties, mention_count, source_documents, context_summary,
                created_at, updated_at, review_status
            )
            SELECT gen_random_uuid(), :tenant_id, :project_id, 'demand_forecast',
                   'Forecast ' || n, '{}', '{}', 1, '{}', '', now(), now(), 'accepted'
            FROM generate_series(1, :count) n
            """
        ),
        {**common, "project_id": project.id, "count": unrelated},
    )
    canonical = Entity(
        tenant_id=project.tenant_id,
        project_id=other_project.id,
        entity_type="demand_forecast",
        canonical_name="Other canonical",
    )
    db_session.add(canonical)
    db_session.flush()
    db_session.execute(
        text(
            """
            INSERT INTO entity_graph_revision_memberships (
                id, tenant_id, project_id, revision_id, canonical_entity_id,
                member_entity_id, membership_status, entity_snapshot,
                created_at, updated_at
            )
            SELECT gen_random_uuid(), :tenant_id, :project_id,
                   (CAST(:revision_ids AS uuid[]))[1 + n % 4],
                   :canonical_id, gen_random_uuid(), 'merged',
                   jsonb_build_object('padding', repeat(md5(n::text), 32)), now(), now()
            FROM generate_series(1, :count) n
            ORDER BY random()
            """
        ),
        {
            **common,
            "project_id": other_project.id,
            "revision_ids": [row.id for row in other_revisions],
            "canonical_id": canonical.id,
            "count": unrelated,
        },
    )
    db_session.commit()
    analyze_table(db_session, "entities")
    analyze_table(db_session, "entity_graph_revision_memberships")
    db_session.commit()

    captured: list[tuple[str, object]] = []

    def _capture(conn, cursor, statement, parameters, context, executemany) -> None:
        captured.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", _capture)
    try:
        response = admin_client.get(
            "/api/ontology/operational-runtime",
            params={"project_id": str(project.id), "entity_type": "shelf_check", "limit": 200},
        )
    finally:
        event.remove(engine, "before_cursor_execute", _capture)

    assert response.status_code == 200, response.text
    body = response.json()
    assert sorted(row["canonical_name"] for row in body["objects"]) == sorted(
        check.canonical_name for check in checks
    )
    assert len(captured) <= 30, "operational projection must not issue per-row reads"

    scanned = {"entities": 0, "entity_graph_revision_memberships": 0}
    raw = db_session.connection().connection.cursor()
    for statement, parameters in captured:
        if not statement.lstrip().upper().startswith(("SELECT", "WITH")):
            continue
        raw.execute(f"EXPLAIN (ANALYZE, FORMAT JSON) {statement}", parameters)
        plan = raw.fetchone()[0][0]["Plan"]
        for table in scanned:
            scanned[table] += _scanned_rows(plan, table)
    db_session.rollback()

    assert scanned["entity_graph_revision_memberships"] == 0, scanned
    assert scanned["entities"] < unrelated // 10, scanned
