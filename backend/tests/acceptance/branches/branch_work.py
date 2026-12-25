"""What the season branch does besides ingest: edits, relationships, assets, dedup."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.assets.edges import AssetEdge
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.tables.data_tables import DataTable
from backend.modules.assets.types import AssetKind
from backend.modules.lineage.service.materializations import record_materialization
from backend.tests.integration.branches.branch_merge_helpers import edit_main_entity
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import _columns

if TYPE_CHECKING:
    from backend.tests.acceptance.branches.scenario import Scenario


def edit_ducks(session: Session, scenario: Scenario) -> None:
    edited = edit_main_entity(
        session,
        session.get(Entity, scenario.teams["Ducks"]),
        conference="Pac-12",
        arena="Autzen",
    )
    session.flush()
    scenario.edited_team_copy_id = edited.id
    scenario.stamped_types.add("team")


def duplicate_team(session: Session, scenario: Scenario) -> uuid.UUID:
    """A second record of the Ducks, created on the branch, with its own rivalry."""

    project = scenario.project
    duplicate = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="team",
        canonical_name="Oregon Ducks",
        aliases=["Oregon"],
        properties={"conference": "Pac-12"},
        source_locator={"url": "https://example.test/oregon"},
    )
    session.add(duplicate)
    session.flush()
    session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=scenario.teams["Wolverines"],
            to_entity_id=duplicate.id,
            relationship_type="rival_of",
            properties={},
            source_locator={"url": "https://example.test/oregon-rivalry"},
        )
    )
    session.flush()
    scenario.teams["Oregon Ducks"] = duplicate.id
    return duplicate.id


def physical_relationships(session: Session, scenario: Scenario) -> None:
    project = scenario.project
    session.add_all(
        [
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=scenario.teams["Badgers"],
                to_entity_id=scenario.teams["Wolverines"],
                relationship_type="rival_of",
                properties={"series": "Big Ten"},
                source_locator={"url": "https://example.test/rivalry"},
                valid_from=datetime(2026, 1, 10, tzinfo=timezone.utc),
                valid_to=datetime(2026, 1, 10, tzinfo=timezone.utc),
            ),
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=scenario.players["Ada Lane"],
                to_entity_id=scenario.players["Ben Ortiz"],
                relationship_type="teammate_of",
                properties={},
                source_locator={"url": "https://example.test/roster"},
                valid_from=datetime(2026, 1, 1, tzinfo=timezone.utc),
            ),
        ]
    )
    session.flush()


def datatables_and_lineage(session: Session, scenario: Scenario) -> None:
    project = scenario.project
    scouting = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Scouting notes",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=_columns("player_id", "note"),
        row_count=4,
        source_filename="scouting.csv",
    )
    scratch = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Draft scratch",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=_columns("player_id"),
        row_count=2,
        source_filename="scratch.csv",
        archived_at=datetime(2026, 1, 20, tzinfo=timezone.utc),
    )
    session.add_all([scouting, scratch])
    session.flush()
    # The table was produced on the branch: its materialization is its history.
    record_materialization(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        asset_kind=AssetKind.DATATABLE,
        asset_id=scouting.id,
    )
    session.add(
        AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind="datatable",
            upstream_id=scenario.box_table_id,
            downstream_kind="datatable",
            downstream_id=scouting.id,
            edge_type="produces",
        )
    )
    session.flush()
    scenario.scouting_table_id = scouting.id
    scenario.archived_table_id = scratch.id


def upload_files(session: Session, client: TestClient, scenario: Scenario) -> None:
    """Upload two files on the branch through the API; archive one of them."""

    ids = []
    for name, body in (("scouting-report.txt", b"scouting report"), ("old-depth-chart.txt", b"v1")):
        response = client.post(
            f"/api/projects/{scenario.project.id}/files/upload",
            headers=scenario.headers,
            files={"file": (name, body, "text/plain")},
        )
        assert response.status_code == 200, response.text
        ids.append(uuid.UUID(response.json()["id"]))
    scenario.file_id, scenario.archived_file_id = ids
    with project_branch_scope(scenario.branch.id):
        archived = session.get(FileAsset, scenario.archived_file_id)
        archived.archived_at = datetime(2026, 1, 21, tzinfo=timezone.utc)
        session.add(archived)
        session.commit()


def resolve(
    session: Session, scenario: Scenario, pairs: list[tuple[uuid.UUID, uuid.UUID]]
) -> uuid.UUID:
    """Resolve each ``(canonical, member)`` with a graph revision made on the branch."""

    project = scenario.project
    baseline = ir.ensure_baseline_entity_graph_revision(
        session, tenant_id=project.tenant_id, project_id=project.id
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=baseline.revision_number + 1,
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=baseline.id,
        source_kind="resolution_run",
    )
    session.add(revision)
    session.flush()
    for canonical, member in pairs:
        session.add(
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical,
                member_entity_id=member,
                membership_status="merged",
            )
        )
    session.commit()
    ir.activate_entity_graph_revision(session, revision_id=revision.id, tenant_id=project.tenant_id)
    return revision.id
