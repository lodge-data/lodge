import uuid

from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions.revision_compaction import (
    compact_legacy_entity_graph_revision_memberships,
)
from backend.modules.ontology.read_models.revision import canonical_entity_id_for_member


def test_self_canonical_revision_row_overrides_inherited_merge(
    db_session: Session,
    project: Project,
) -> None:
    canonical, member = _entity_pair(db_session, project)
    parent = _revision(db_session, project=project, revision_number=1)
    child = _revision(
        db_session,
        project=project,
        revision_number=2,
        parent_revision_id=parent.id,
    )
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=parent.id,
            canonical_entity_id=canonical.id,
            member_entity_id=member.id,
            membership_status="merged",
        )
    )
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=child.id,
            canonical_entity_id=member.id,
            member_entity_id=member.id,
            membership_status="merged",
        )
    )
    db_session.commit()

    assert (
        canonical_entity_id_for_member(
            db_session,
            active_revision_id=child.id,
            entity_id=member.id,
        )
        == member.id
    )


def test_compacts_legacy_memberships_without_losing_split_override(
    db_session: Session,
    project: Project,
) -> None:
    canonical, member = _entity_pair(db_session, project)
    parent = _revision(db_session, project=project, revision_number=1)
    child = _revision(
        db_session,
        project=project,
        revision_number=2,
        parent_revision_id=parent.id,
    )
    grandchild = _revision(
        db_session,
        project=project,
        revision_number=3,
        parent_revision_id=child.id,
    )
    db_session.add_all(
        [
            _membership(project, parent, canonical, canonical),
            _membership(project, parent, member, member),
            _membership(project, child, canonical, canonical),
            _membership(project, child, canonical, member),
            _membership(project, grandchild, canonical, canonical),
            _membership(project, grandchild, member, member),
        ]
    )
    db_session.commit()

    result = compact_legacy_entity_graph_revision_memberships(
        db_session,
        project_id=project.id,
    )
    db_session.commit()

    assert result.revisions_compacted == 3
    assert result.membership_rows_removed == 4
    remaining = db_session.exec(select(EntityGraphRevisionMembership)).all()
    remaining_keys = [
        (row.revision_id, row.canonical_entity_id, row.member_entity_id) for row in remaining
    ]
    assert remaining_keys == [
        (child.id, canonical.id, member.id),
        (grandchild.id, member.id, member.id),
    ]
    assert (
        canonical_entity_id_for_member(
            db_session,
            active_revision_id=child.id,
            entity_id=member.id,
        )
        == canonical.id
    )
    assert (
        canonical_entity_id_for_member(
            db_session,
            active_revision_id=grandchild.id,
            entity_id=member.id,
        )
        == member.id
    )
    for revision in (parent, child, grandchild):
        db_session.refresh(revision)
        assert revision.metadata_json["membership_mode"] == "canonical_overrides"
        assert revision.metadata_json["legacy_membership_compacted"] is True
        assert "membership_count" not in revision.metadata_json


def _entity_pair(db_session: Session, project: Project) -> tuple[Entity, Entity]:
    canonical = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=f"Canonical {uuid.uuid4()}",
        aliases=[],
        properties={},
        mention_count=1,
    )
    member = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=f"Member {uuid.uuid4()}",
        aliases=[],
        properties={},
        mention_count=1,
    )
    db_session.add_all([canonical, member])
    db_session.flush()
    return canonical, member


def _revision(
    db_session: Session,
    *,
    project: Project,
    revision_number: int,
    parent_revision_id: uuid.UUID | None = None,
) -> EntityGraphRevision:
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=revision_number,
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=parent_revision_id,
        source_kind="entity_resolution_run",
        metadata_json={},
    )
    db_session.add(revision)
    db_session.flush()
    return revision


def _membership(
    project: Project,
    revision: EntityGraphRevision,
    canonical: Entity,
    member: Entity,
) -> EntityGraphRevisionMembership:
    return EntityGraphRevisionMembership(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_id=revision.id,
        canonical_entity_id=canonical.id,
        member_entity_id=member.id,
        membership_status="merged",
    )
