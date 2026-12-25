"""A merged record stays while any record folded into it still has a source.

The world is a roster sheet and other sheets that list the same player under
another spelling. Resolution folded the spellings into the record the roster
row made. When the roster respells the player, that row vanishes: the record
must stay, because the other sheets still list the player, and must go only
when the last of them stops.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, delete, select

from backend.core.ontology.provenance.contributions import cleanup_document_entity_contributions
from backend.models.base import utcnow
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import (
    ARCHIVE_REASON_SOURCE_REMOVED,
    ARCHIVE_REASON_USER,
    Entity,
)
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.tabular_mapping.sources.quarantine import (
    quarantine_unreadable_mapping_outputs,
)
from backend.tests.integration.tabular.merged_record_world import Sheets, World, other_sheet


@pytest.fixture
def world(db_session: Session, project: Project) -> World:
    return World(db_session, project)


def test_a_respelled_roster_row_keeps_the_player_other_sheets_still_list(world: World) -> None:
    _other, member = other_sheet(world)
    world.merge(member)

    world.sync()
    assert not world.removed
    # The survivor no longer has evidence of its own, so every later sync looks
    # at it again as a record nothing explains.
    assert not world.session.exec(
        select(EntityTabularContribution.id).where(
            EntityTabularContribution.entity_id == world.survivor.id
        )
    ).all()
    world.sync()
    assert not world.removed


def test_the_same_sheets_new_spelling_keeps_the_player(world: World) -> None:
    # The roster lists the player only under the new spelling, on the row it still has.
    world.merge(world.teammate)

    world.sync()

    assert not world.removed


def test_the_player_goes_when_every_spelling_leaves_the_sheet(world: World) -> None:
    respelled = world.entity("Player, Respelled")
    world.list_on(world.mapping, world.run.id, respelled, "p-3")
    world.merge(respelled)

    world.sync()

    assert world.removed


def test_the_player_goes_when_the_last_sheet_listing_them_stops(world: World) -> None:
    other, member = other_sheet(world)
    world.merge(member)
    world.sync()
    assert not world.removed

    other.sync()

    assert world.removed


def test_the_last_sheet_leaves_a_player_whose_own_sheet_keeps_missing_rows(
    db_session: Session, project: Project
) -> None:
    world = World(db_session, project, policy="keep")
    other, member = other_sheet(world)
    world.merge(member)
    db_session.exec(  # type: ignore[call-overload]
        delete(EntityTabularContribution).where(
            col(EntityTabularContribution.entity_id) == world.survivor.id
        )
    )
    db_session.commit()

    other.sync()

    assert not world.removed


def _document(world: World, name: str, entity: Entity) -> Document:
    document = Document(
        tenant_id=world.project.tenant_id,
        project_id=world.project.id,
        title=name,
        source_path=f"{name}.pdf",
        content_hash=uuid.uuid4().hex,
    )
    world.session.add(document)
    world.session.flush()
    entity.source_documents = [str(document.id)]
    world.session.add(entity)
    world.session.add(
        EntityDocumentContribution(
            tenant_id=world.project.tenant_id,
            project_id=world.project.id,
            document_id=document.id,
            entity_id=entity.id,
            mention_count=1,
        )
    )
    world.session.commit()
    return document


def _remove_document(world: World, document: Document) -> None:
    cleanup_document_entity_contributions(
        world.session,
        project_id=world.project.id,
        document_id=document.id,
        tenant_id=world.project.tenant_id,
    )
    world.session.commit()


def test_removing_a_document_keeps_a_record_another_document_supports(world: World) -> None:
    world.session.exec(  # type: ignore[call-overload]
        delete(EntityTabularContribution).where(
            col(EntityTabularContribution.entity_id) == world.survivor.id
        )
    )
    world.survivor.source_asset_kind = AssetKind.DOCUMENT.value
    world.survivor.source_mapping_id = None
    member = world.entity("Player, Respelled")
    first = _document(world, "first", world.survivor)
    second = _document(world, "second", member)
    world.merge(member)

    _remove_document(world, first)
    assert not world.removed

    _remove_document(world, second)
    assert world.removed


def test_removing_an_unreadable_sheet_keeps_a_player_another_sheet_lists(world: World) -> None:
    other, member = other_sheet(world)
    world.merge(member)

    def unreadable(owner: World) -> None:
        quarantine_unreadable_mapping_outputs(
            world.session,
            project=world.project,
            mapping=owner.mapping,
            datatable=owner.table,
            actor_id=None,
        )
        # Quarantine leaves the evidence rows for a later repair.
        world.session.exec(  # type: ignore[call-overload]
            delete(EntityTabularContribution).where(
                col(EntityTabularContribution.mapping_id) == owner.mapping.id
            )
        )
        world.session.commit()

    unreadable(world)
    assert not world.removed

    unreadable(other)
    assert world.removed


def test_a_respelled_roster_keeps_the_players_agreements_linked(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = Sheets(db_session, project, monkeypatch)
    assert world.agreement_names_player()

    world.roster_names = ["Nole Vanson", "Ana Ruiz"]
    for _ in range(2):
        world.sync(world.roster, world.contracts, world.agreements)

        assert world.player.archived_at is None
        assert world.agreement_names_player()


def test_a_player_who_left_every_sheet_comes_back_with_their_agreements(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = Sheets(db_session, project, monkeypatch)
    world.roster_names = ["Nole Vanson", "Ana Ruiz"]
    world.contract_names = ["Ben Okoye"]
    world.sync(world.roster, world.contracts, world.agreements)
    assert world.player.archived_at is not None
    assert world.player.archived_reason == ARCHIVE_REASON_SOURCE_REMOVED
    assert not world.agreement_names_player()

    world.contract_names = ["Nole Vansen", "Ben Okoye"]
    world.sync(world.contracts, world.agreements)

    assert world.player.archived_at is None
    assert world.player.archived_reason is None
    assert world.agreement_names_player()


@pytest.mark.parametrize("reason", [ARCHIVE_REASON_USER, None])
def test_a_player_removed_any_other_way_stays_removed(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, reason: str | None
) -> None:
    world = Sheets(db_session, project, monkeypatch)
    world.roster_names = ["Nole Vanson", "Ana Ruiz"]
    world.sync(world.roster)
    world.player.archived_at = utcnow()
    world.player.archived_reason = reason
    db_session.add(world.player)
    db_session.commit()

    world.sync(world.contracts, world.agreements)

    assert world.player.archived_at is not None
    assert not world.agreement_names_player()
