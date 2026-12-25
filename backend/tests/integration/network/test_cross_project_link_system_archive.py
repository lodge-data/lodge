"""System archives keep a reason for records other projects link to (rule 6).

A materialization cleanup, a row-agent cleanup, a purge or a removed source
document archives entities without a person asking. When another project links
to one of them, the archive writes a tombstone that says why, so the link reads
"deleted record" with its reason. Each archive batch probes inbound links once.
Reviving the entity (a rerun that finds its source row again, or a restore)
lifts the tombstone.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.ontology.provenance.contributions import (
    cleanup_document_entity_contributions,
    record_entity_document_contribution,
)
from backend.core.ontology.purge.statements import archive_entities
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.assets.edges import AssetEdge
from backend.models.base import utcnow
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_tombstones import EntityTombstone
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.tables.data_tables import DataTable
from backend.modules.asset_graph.assets.tabular_agent_entities_cleanup import (
    cleanup_stale_row_agent_contributions,
)
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle import apply_asset_lifecycle
from backend.modules.ontology.foreign_inbound import (
    RETIRED_REASON,
    SOURCE_DOCUMENT_REMOVED_REASON,
    SOURCE_ROW_REMOVED_REASON,
    tombstone_archived_with_inbound_links,
)
from backend.modules.ontology.tabular_mapping.materialization import existing_entity_updates
from backend.modules.ontology.tabular_mapping.materialization.entities import tabular_entity_value
from backend.modules.ontology.tabular_mapping.materialization.stale_output_rows import (
    archive_materialization_entity_ids,
)
from backend.modules.ontology.tabular_mapping.projectors.agent_entity import (
    tabular_agent_entity_write_scope,
)
from backend.modules.project_branches.foreign_link_checks import (
    lock_and_check_foreign_targets,
    unresolved_foreign_targets,
)
from backend.tests.support.branch_main_writes import new_branch, projection_envelope
from backend.tests.support.cross_project_world import TYPE_NAME, add_entity, build_world

pytestmark = pytest.mark.integration


def _link(session: Session, world, target=None) -> None:
    create_relationship(
        session,
        world.home.id,
        world.person.id,
        (target or world.team).id,
        TYPE_NAME,
        projection_envelope=projection_envelope(session, world.home),
    )
    session.commit()


@pytest.fixture
def statements(db_session: Session):
    """Record the SQL statements that contain a needle, until the test ends."""

    listeners = []

    def watch(needle: str) -> list[str]:
        seen: list[str] = []

        def _record(_conn, _cursor, statement, *_args) -> None:
            if needle in statement:
                seen.append(statement)

        event.listen(db_session.get_bind(), "before_cursor_execute", _record)
        listeners.append(_record)
        return seen

    yield watch
    for listener in listeners:
        event.remove(db_session.get_bind(), "before_cursor_execute", listener)


def test_materialization_archive_tombstones_only_linked_entities_in_one_probe(
    db_session: Session, project, admin_user, statements
) -> None:
    world = build_world(db_session, project, admin_user.id)
    unlinked = add_entity(db_session, world.owner, "Eagles", "team")
    db_session.commit()
    _link(db_session, world)

    probes = statements("lodge_inbound_linked_entities")
    archived = archive_materialization_entity_ids(
        db_session,
        [world.team.id, unlinked.id],
        project_id=world.owner.id,
        tenant_id=world.owner.tenant_id,
    )
    db_session.commit()

    assert set(archived) == {world.team.id, unlinked.id}
    assert len(probes) == 1
    assert db_session.get(EntityTombstone, world.team.id).reason == SOURCE_ROW_REMOVED_REASON
    assert db_session.get(EntityTombstone, unlinked.id) is None


def test_a_project_nobody_links_into_writes_no_tombstone(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _link(db_session, world)
    world.person.archived_at = utcnow()
    db_session.add(world.person)
    db_session.flush()

    written = tombstone_archived_with_inbound_links(
        db_session, world.home.id, [world.person.id], reason=SOURCE_ROW_REMOVED_REASON
    )

    assert written == 0
    assert db_session.get(EntityTombstone, world.person.id) is None
    db_session.rollback()


def test_unknown_reason_is_refused(db_session: Session, project, admin_user) -> None:
    world = build_world(db_session, project, admin_user.id)
    with pytest.raises(ValueError, match="unknown archive tombstone reason"):
        tombstone_archived_with_inbound_links(
            db_session, world.owner.id, [world.team.id], reason="because"
        )


def test_removing_the_last_source_document_tombstones_a_linked_entity(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    owner = world.owner
    document = Document(
        tenant_id=owner.tenant_id, project_id=owner.id, title="Roster", source_path="roster.txt"
    )
    db_session.add(document)
    db_session.flush()
    world.team.source_documents = [str(document.id)]
    world.team.mention_count = 1
    db_session.add(world.team)
    record_entity_document_contribution(
        db_session,
        project_id=owner.id,
        document_id=document.id,
        entity_id=world.team.id,
        tenant_id=owner.tenant_id,
        projection_envelope=projection_envelope(db_session, owner),
    )
    db_session.commit()
    _link(db_session, world)

    cleanup_document_entity_contributions(
        db_session, project_id=owner.id, document_id=document.id, tenant_id=owner.tenant_id
    )
    db_session.commit()

    db_session.expire_all()
    assert db_session.get(type(world.team), world.team.id).archived_at is not None
    tombstone = db_session.get(EntityTombstone, world.team.id)
    assert tombstone is not None and tombstone.reason == SOURCE_DOCUMENT_REMOVED_REASON


def test_a_revived_target_is_live_again_for_the_merge_check(
    db_session: Session, project, admin_user, statements
) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope

    world = build_world(db_session, project, admin_user.id)
    branch = new_branch(db_session, world.home)
    with selected_branch_scope(branch.id):
        _link(db_session, world)
    archive_materialization_entity_ids(
        db_session, [world.team.id], project_id=world.owner.id, tenant_id=world.owner.tenant_id
    )
    db_session.commit()
    assert [problem["state"] for problem in unresolved_foreign_targets(db_session, branch.id)] == [
        "tombstoned"
    ]
    with pytest.raises(ValueError, match="Cannot merge 1 links"):
        lock_and_check_foreign_targets(db_session, branch.id)
    db_session.rollback()

    # A revive that leaves an old tombstone behind (rows revived before revives
    # lifted it): the tombstone no longer means anything while the entity is live.
    db_session.execute(
        text("UPDATE entities SET archived_at = NULL WHERE id = :id"), {"id": world.team.id}
    )
    db_session.commit()
    assert unresolved_foreign_targets(db_session, branch.id) == []
    edge_scans = statements("FROM entity_relationships r")
    lock_and_check_foreign_targets(db_session, branch.id)
    assert len(edge_scans) == 1
    db_session.rollback()


def _archived(session: Session, entity_id) -> bool:
    session.expire_all()
    return session.get(Entity, entity_id).archived_at is not None


def _reason(session: Session, entity_id) -> str | None:
    tombstone = session.get(EntityTombstone, entity_id)
    return tombstone.reason if tombstone is not None else None


def test_legacy_document_cleanup_tombstones_a_linked_entity(
    db_session: Session, project, admin_user
) -> None:
    """A document indexed before contribution tracking is cleaned up through its edges."""

    world = build_world(db_session, project, admin_user.id)
    owner = world.owner
    document = Document(
        tenant_id=owner.tenant_id, project_id=owner.id, title="Old roster", source_path="old.txt"
    )
    db_session.add(document)
    db_session.flush()
    world.team.source_documents = [str(document.id)]
    world.team.mention_count = 1
    db_session.add(world.team)
    db_session.add(
        AssetEdge(
            tenant_id=owner.tenant_id,
            upstream_kind=AssetKind.DOCUMENT.value,
            upstream_id=document.id,
            downstream_kind=AssetKind.ENTITY.value,
            downstream_id=world.team.id,
            edge_type="produces",
        )
    )
    db_session.commit()
    _link(db_session, world)

    cleanup = cleanup_document_entity_contributions(
        db_session, project_id=owner.id, document_id=document.id, tenant_id=owner.tenant_id
    )
    db_session.commit()

    assert cleanup["legacy"] == 1
    assert _archived(db_session, world.team.id)
    assert _reason(db_session, world.team.id) == SOURCE_DOCUMENT_REMOVED_REASON


def test_row_agent_cleanup_tombstones_a_linked_entity(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    owner = world.owner
    table = DataTable(
        tenant_id=owner.tenant_id,
        project_id=owner.id,
        display_name="Teams",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[],
        source_filename="teams.csv",
    )
    db_session.add(table)
    db_session.flush()
    db_session.add(
        OntologyEntityContribution(
            tenant_id=owner.tenant_id,
            project_id=owner.id,
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=table.id,
            write_scope=tabular_agent_entity_write_scope(table.id),
            contribution_key="row-1",
            extractor_id="row-agent",
            entity_type="team",
            entity_name="Hawks",
            canonical_entity_id=world.team.id,
        )
    )
    db_session.commit()
    _link(db_session, world)

    cleanup = cleanup_stale_row_agent_contributions(
        db_session, table, active_contribution_keys=set()
    )
    db_session.commit()

    assert cleanup["entities_archived"] == 1
    assert _archived(db_session, world.team.id)
    assert _reason(db_session, world.team.id) == SOURCE_ROW_REMOVED_REASON


def test_a_purge_archive_tombstones_each_linked_entity_with_its_reason(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    from_document = add_entity(db_session, world.owner, "Eagles", "team")
    unlinked = add_entity(db_session, world.owner, "Owls", "team")
    db_session.commit()
    _link(db_session, world)
    _link(db_session, world, target=from_document)

    archive_entities(
        db_session,
        world.owner.id,
        {
            SOURCE_ROW_REMOVED_REASON: [world.team.id, unlinked.id],
            SOURCE_DOCUMENT_REMOVED_REASON: [from_document.id],
        },
    )
    db_session.commit()

    assert all(_archived(db_session, e.id) for e in (world.team, from_document, unlinked))
    assert _reason(db_session, world.team.id) == SOURCE_ROW_REMOVED_REASON
    assert _reason(db_session, from_document.id) == SOURCE_DOCUMENT_REMOVED_REASON
    assert _reason(db_session, unlinked.id) is None


def test_a_rerun_that_revives_an_entity_lifts_its_archive_tombstone(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _link(db_session, world)
    archive_materialization_entity_ids(
        db_session, [world.team.id], project_id=world.owner.id, tenant_id=world.owner.tenant_id
    )
    db_session.commit()
    assert _reason(db_session, world.team.id) == SOURCE_ROW_REMOVED_REASON

    changed = existing_entity_updates.persist_existing_tabular_entity_updates(
        db_session, values=[tabular_entity_value(db_session.get(Entity, world.team.id))]
    )
    db_session.commit()

    assert changed == {world.team.id}
    assert not _archived(db_session, world.team.id)
    assert _reason(db_session, world.team.id) is None


def test_archiving_through_the_asset_lifecycle_tombstones_and_restore_lifts(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _link(db_session, world)

    for action in ("archive", "restore"):
        apply_asset_lifecycle(
            db_session,
            kind=AssetKind.ENTITY,
            asset_id=world.team.id,
            project_id=world.owner.id,
            action=action,
            actor_id=admin_user.id,
        )
        db_session.commit()
        expected = RETIRED_REASON if action == "archive" else None
        assert _archived(db_session, world.team.id) is (action == "archive")
        assert _reason(db_session, world.team.id) == expected
