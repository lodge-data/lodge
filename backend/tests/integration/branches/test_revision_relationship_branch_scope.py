"""Revision activation audits the selected overlay and preserves Main."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import ARCHIVE_REASON_MERGE, Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import EntityGraphRevisionMembership
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    activate_entity_graph_revision,
)
from backend.modules.ontology.identity_resolution.types import IdentityResolutionError
from backend.modules.ontology.relationship_integrity import (
    relationship_integrity_row,
    suppress_revision_specialization_self_loop_relationships,
)
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.tests.unit.network.test_entity_graph_revision_relationship_integrity import (
    _revision,
    _seed_related_entities,
    _seed_specialization_entities,
)


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name=str(uuid.uuid4()),
    )
    session.add(branch)
    session.flush()
    return branch


def test_activation_ignores_replaced_main_relationship(
    db_session: Session,
    project: Project,
) -> None:
    source, archived = _seed_related_entities(db_session, project)
    archived.archived_at = datetime.now(timezone.utc)
    replacement = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="organization",
        canonical_name="Current team",
    )
    db_session.add_all([archived, replacement])
    branch = _branch(db_session, project)
    original = db_session.exec(
        select(EntityRelationship).where(
            EntityRelationship.from_entity_id == source.id,
        )
    ).one()
    original_id = original.id
    db_session.commit()
    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            original,
            resource_kind="relationship",
            display_name="related_to",
        )
        working.to_entity_id = replacement.id
        db_session.add(working)
        candidate = _revision(db_session, project, revision_number=1, status="inactive")
        db_session.commit()
        activated = activate_entity_graph_revision(
            db_session,
            revision_id=candidate.id,
            tenant_id=project.tenant_id,
        )
        assert activated.metadata_json["relationship_integrity"]["passed"] is True
        db_session.commit()
        # The normal read-only audit uses the same overlay as the activation gate.
        db_session.execute(text("SET TRANSACTION READ ONLY"))
        counts = relationship_integrity_row(
            db_session,
            project,
            active_revision_id=None,
            memberships_staged=False,
        )
        assert counts["archived_endpoint_edges"] == 0
        assert counts["audit_total_relationships"] == 1
        db_session.rollback()
    main = db_session.get(EntityRelationship, original_id)
    assert main is not None and main.to_entity_id == archived.id
    assert main.review_status == "accepted"


@pytest.mark.parametrize("edge_scope", ["main", "selected", "other"])
def test_activation_checks_inherited_and_selected_edges_only(
    db_session: Session,
    project: Project,
    edge_scope: str,
) -> None:
    source, archived = _seed_related_entities(db_session, project)
    archived.archived_at = datetime.now(timezone.utc)
    archived.archived_reason = ARCHIVE_REASON_MERGE
    db_session.add(archived)
    selected, other = _branch(db_session, project), _branch(db_session, project)
    if edge_scope != "main":
        db_session.execute(
            text("UPDATE entity_relationships SET project_branch_id=:b WHERE from_entity_id=:e"),
            {"b": selected.id if edge_scope == "selected" else other.id, "e": source.id},
        )
    db_session.commit()
    with selected_branch_scope(selected.id):
        candidate = _revision(db_session, project, revision_number=1, status="inactive")
        db_session.commit()
        if edge_scope == "other":
            activated = activate_entity_graph_revision(
                db_session,
                revision_id=candidate.id,
                tenant_id=project.tenant_id,
            )
            assert activated.metadata_json["relationship_integrity"]["passed"] is True
        else:
            with pytest.raises(IdentityResolutionError, match="archived_endpoint_edges=1"):
                activate_entity_graph_revision(
                    db_session,
                    revision_id=candidate.id,
                    tenant_id=project.tenant_id,
                )
        db_session.rollback()


@pytest.mark.parametrize("relationship_count", [1, 501])
def test_specialization_suppression_copies_inherited_relationship(
    db_session: Session,
    project: Project,
    relationship_count: int,
) -> None:
    source, target = _seed_specialization_entities(db_session, project)
    original = db_session.exec(
        select(EntityRelationship).where(
            EntityRelationship.from_entity_id == source.id,
        )
    ).one()
    original_id = original.id
    db_session.add_all(
        [
            EntityRelationship(
                project_id=project.id,
                tenant_id=project.tenant_id,
                from_entity_id=source.id,
                to_entity_id=target.id,
                relationship_type="specialization_of",
            )
            for _ in range(relationship_count - 1)
        ]
    )
    branch = _branch(db_session, project)
    db_session.commit()
    with selected_branch_scope(branch.id):
        candidate = _revision(db_session, project, revision_number=1, status="inactive")
        db_session.add(
            EntityGraphRevisionMembership(
                project_id=project.id,
                tenant_id=project.tenant_id,
                revision_id=candidate.id,
                member_entity_id=target.id,
                canonical_entity_id=source.id,
                membership_status="merged",
            )
        )
        db_session.flush()
        assert (
            suppress_revision_specialization_self_loop_relationships(
                db_session,
                revision=candidate,
            )
            == relationship_count
        )
        visible_rows = db_session.exec(
            select(EntityRelationship).where(
                EntityRelationship.from_entity_id == source.id,
            )
        ).all()
        assert len(visible_rows) == relationship_count
        assert all(row.review_status == "suppressed" for row in visible_rows)
        visible = visible_rows[0]
        assert visible.id != original_id
        assert visible.project_branch_id == branch.id
        assert visible.review_status == "suppressed"
        assert visible.properties["identity_resolution_suppression"]["revision_id"] == str(
            candidate.id
        )
        db_session.commit()
    main = db_session.get(EntityRelationship, original_id)
    assert main is not None and main.review_status == "accepted"
