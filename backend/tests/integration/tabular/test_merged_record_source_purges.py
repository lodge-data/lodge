"""Every other way a source leaves counts the records folded into a survivor too.

A purged mapping, a purged table, removed row-agent output and a mapping a
branch retired: each must keep a player another sheet still lists, and take the
player with the last one.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

import pytest
from sqlmodel import Session, col, delete, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ontology.purge.core import purge_connector_ontology
from backend.core.ontology.purge.mapping import purge_tabular_mapping_outputs
from backend.models.knowledge.entities import ARCHIVE_REASON_MERGE, ARCHIVE_REASON_SOURCE_REMOVED
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.project_branch_changes import ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.modules.asset_graph.assets.tabular_agent_entities_cleanup import (
    cleanup_stale_row_agent_contributions,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.identity_resolution.revisions.survivor_sources import (
    RemovedSource,
    survivors_with_sources,
)
from backend.modules.ontology.tabular_mapping.materialization.merged_member_sources import (
    MergedMemberSources,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.projectors.agent_entity import (
    tabular_agent_entity_write_scope,
)
from backend.tests.integration.tabular.merged_record_world import Sheets, World, other_sheet
from backend.tests.support.branch_main_writes import new_branch

pytestmark = pytest.mark.integration


@pytest.fixture
def world(db_session: Session, project: Project) -> World:
    return World(db_session, project)


def _purge_mapping(world: World) -> None:
    world.mapping.status = "retired"
    world.session.add(world.mapping)
    world.session.commit()
    for dry_run in (True, False):
        purge_tabular_mapping_outputs(
            world.session,
            mapping=world.mapping,
            tenant_id=world.project.tenant_id,
            actor_id=None,
            dry_run=dry_run,
        )
    world.session.commit()


def _purge_table(world: World) -> None:
    purge_connector_ontology(
        world.session,
        project_id=world.project.id,
        tenant_id=world.project.tenant_id,
        document_ids=[],
        document_chunk_ids=[],
        datatable_ids=[world.table.id],
        dry_run=False,
    )
    world.session.commit()


@pytest.mark.parametrize("purge", [_purge_mapping, _purge_table])
def test_a_purge_keeps_a_player_another_sheet_lists(
    world: World, purge: Callable[[World], None]
) -> None:
    other, member = other_sheet(world)
    world.merge(member)

    purge(world)
    assert not world.removed

    purge(other)
    assert world.removed
    assert world.survivor.archived_reason == ARCHIVE_REASON_SOURCE_REMOVED
    world.session.refresh(member)
    assert member.archived_reason == ARCHIVE_REASON_MERGE


def _agent_row(world: World, entity_id: uuid.UUID) -> None:
    world.session.add(
        OntologyEntityContribution(
            tenant_id=world.project.tenant_id,
            project_id=world.project.id,
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=world.table.id,
            write_scope=tabular_agent_entity_write_scope(world.table.id),
            contribution_key="row-1",
            extractor_id="row-agent",
            entity_type="player",
            entity_name="Player, Respelled",
            canonical_entity_id=entity_id,
        )
    )
    world.session.commit()


def test_a_player_an_agent_read_from_another_sheet_stays_until_that_row_goes(
    world: World,
) -> None:
    other = World(world.session, world.project)
    member = world.entity("Player, Respelled")
    _agent_row(other, member.id)
    world.merge(member)

    world.sync()
    assert not world.removed

    cleanup = cleanup_stale_row_agent_contributions(
        world.session, other.table, active_contribution_keys=set()
    )
    world.session.commit()
    assert cleanup["entities_archived"] >= 1
    assert world.removed
    assert world.survivor.archived_reason == ARCHIVE_REASON_SOURCE_REMOVED


def test_removing_agent_output_keeps_a_player_another_sheet_lists(world: World) -> None:
    _other, member = other_sheet(world)
    world.session.exec(  # type: ignore[call-overload]
        delete(EntityTabularContribution).where(
            col(EntityTabularContribution.entity_id) == world.survivor.id
        )
    )
    _agent_row(world, world.survivor.id)
    world.merge(member)

    cleanup_stale_row_agent_contributions(
        world.session, world.table, active_contribution_keys=set()
    )
    world.session.commit()

    assert not world.removed


def test_a_replaced_mapping_takes_the_player_only_it_still_listed(world: World) -> None:
    other, member = other_sheet(world)
    world.merge(member)
    world.sync()
    assert not world.removed
    # A new version of the other sheet's mapping replaces the old one and no
    # longer lists the respelled player.
    session = world.session
    old = other.mapping
    session.refresh(old)
    replacement = TabularOntologyMapping(
        **old.model_dump(exclude={"id", "status", "version"}),
        status="superseded",
        version=old.version + 1,
    )
    session.add(replacement)
    session.commit()

    def replaced() -> list[list[uuid.UUID]]:
        return list(
            MergedMemberSources(
                session,
                mapping=replacement,
                row_result=MaterializedRows(seen_entity_keys={"p-1"}, entity_count=1),
            ).left_by_replaced([old.id], replaced_datatable_ids=())
        )

    old.status = "superseded"
    session.add(old)
    session.flush()
    replacement.status = "active"
    session.add(replacement)
    session.commit()
    assert replaced() == [[world.survivor.id]]

    world.list_on(replacement, other.run.id, member, "p-1")
    assert replaced() == []


def test_a_mapping_a_branch_retired_supports_nothing_on_that_branch(world: World) -> None:
    other, member = other_sheet(world)
    world.merge(member)
    branch = new_branch(world.session, world.project)
    world.session.refresh(other.mapping)
    with project_branch_scope(branch.id):
        retired = TabularOntologyMapping(
            **other.mapping.model_dump(exclude={"id", "status", "project_branch_id"}),
            project_branch_id=branch.id,
            status="superseded",
        )
        world.session.add(retired)
        world.session.flush()
        # The write guard recorded a new row; say it stands for Main's mapping.
        change = world.session.exec(
            select(ProjectBranchChange).where(ProjectBranchChange.resource_id == retired.id)
        ).one()
        change.logical_resource_id = other.mapping.id
        world.session.add(change)
        world.session.commit()

    def kept() -> set[uuid.UUID]:
        return survivors_with_sources(
            world.session,
            project_id=world.project.id,
            entity_ids=[world.survivor.id],
            removed=RemovedSource(mapping_ids=(world.mapping.id,), datatable_ids=None),
        )

    assert kept() == {world.survivor.id}
    with project_branch_scope(branch.id):
        assert kept() == set()


def test_a_kept_player_loses_only_what_the_departed_row_said(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = Sheets(db_session, project, monkeypatch, with_details=True)
    # What activation leaves on a survivor: the member's value, and whose it is.
    world.player.properties = {**world.player.properties, "agent": "Lee"}
    world.player.fold_provenance = {"property:agent": [str(world.folded.id), "Lee"]}
    db_session.add(world.player)
    db_session.commit()
    assert world.player.properties["jersey"] == "11"

    world.roster_names = ["Nole Vanson", "Ana Ruiz"]
    world.sync(world.roster)

    assert world.player.archived_at is None
    assert "jersey" not in world.player.properties
    assert world.player.properties["agent"] == "Lee"


def test_a_synced_value_says_when_it_changed_not_when_it_was_synced(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = Sheets(db_session, project, monkeypatch, with_details=True)

    def changed() -> bool:
        row = db_session.exec(
            select(OntologyPropertyProvenance).where(
                OntologyPropertyProvenance.entity_id == world.player.id,
                OntologyPropertyProvenance.mapping_id == world.roster[1].id,
                OntologyPropertyProvenance.property_name == "jersey",
            )
        ).one()
        return row.value_changed_at is not None

    world.sync(world.roster)
    assert not changed()

    world.jersey = "12"
    world.sync(world.roster)
    assert changed()
