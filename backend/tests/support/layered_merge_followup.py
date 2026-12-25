"""Work that happens around a merge of the layered-merge fixture.

- ``build_sibling``: a branch forked before the merge, with its own entity and a
  fact on a Main entity; its view (Main plus its rows) must not depend on how
  the fixture branch merged.
- ``build_followup``: after the merge, Main edits and upserts rows the merge
  brought (a member's rows under the layered merge, relabelled rows under the
  current one), then a second branch copies one of them, adds facts, deletes a
  merged relationship and entity, creates an entity, and commits. Merging it
  the same way must leave the same Main.

Every row is named in the fixture's ``labels``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, SQLModel

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.project_branches import ProjectBranch
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    record_branch_deletion,
    record_working_copy_change,
)
from backend.tests.support.layered_merge_fixture import (
    _commit_everything,
    _label_working_copies,
)
from backend.tests.support.layered_merge_rows import LayeredMergeFixture, entity_row, value_row


def named(fixture: LayeredMergeFixture, name: str) -> Any:
    (row_id,) = [row_id for row_id, label in fixture.labels.items() if label == name]
    return row_id


def _branch(session: Session, fixture: LayeredMergeFixture, name: str, label: str) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=fixture.project.tenant_id,
        project_id=fixture.project.id,
        name=name,
        clock_at=datetime.now(timezone.utc),
    )
    fixture.add(session, label, branch)
    session.commit()
    return branch


def build_sibling(session: Session, fixture: LayeredMergeFixture) -> ProjectBranch:
    sibling = _branch(session, fixture, "Layered merge sibling", "sibling")
    keep = session.get(Entity, named(fixture, "keep"))
    with selected_branch_scope(sibling.id):
        fixture.add(
            session,
            "sibling_entity",
            entity_row(fixture, "sibling_entity", project_branch_id=sibling.id),
        )
        fixture.add(
            session,
            "sibling_note",
            value_row(fixture, "note", "sibling", entity=keep, project_branch_id=sibling.id),
        )
        session.commit()
    return sibling


def _upsert(session: Session, table: str, values: dict[str, Any], keys: list[str], **where: Any):
    statement = insert(SQLModel.metadata.tables[table]).values(**values)
    return session.execute(
        statement.on_conflict_do_update(
            index_elements=keys,
            index_where=where.get("index_where"),
            set_=where["set_"],
        ).returning(SQLModel.metadata.tables[table].c.id)
    ).scalar_one()


def _main_edits(session: Session, fixture: LayeredMergeFixture) -> None:
    from sqlalchemy import text

    project = fixture.project
    new_id, peer_id = named(fixture, "new"), named(fixture, "peer")
    with selected_branch_scope(None):
        new = session.get(Entity, new_id)
        assert new is not None
        new.properties = {"tier": "main"}
        session.add(new)
        session.commit()
        value_id = _upsert(
            session,
            "ontology_property_values",
            {
                "tenant_id": project.tenant_id,
                "project_id": project.id,
                "target_kind": "entity",
                "entity_id": new_id,
                "property_name": "status",
                "raw_text": "main-upsert",
                "value_text": "main-upsert",
            },
            ["project_branch_id", "entity_id", "property_name"],
            index_where=text("entity_id IS NOT NULL"),
            set_={"value_text": "main-upsert", "raw_text": "main-upsert"},
        )
        assert fixture.labels[value_id] == "new_status"
        profile_id = _upsert(
            session,
            "entity_profiles",
            {
                "tenant_id": project.tenant_id,
                "project_id": project.id,
                "entity_id": new_id,
                "display_name": "Main profile",
                "source_fingerprint": "main-upsert",
            },
            ["tenant_id", "project_id", "project_branch_id", "entity_id"],
            set_={"display_name": "Main profile"},
        )
        fixture.labels.setdefault(profile_id, "main_new_profile")
        peer = session.get(Entity, peer_id)
        fixture.add(session, "main_peer_rank", value_row(fixture, "rank", "1", entity=peer))
        session.commit()


def build_followup(session: Session, fixture: LayeredMergeFixture) -> LayeredMergeFixture:
    _main_edits(session, fixture)
    second = LayeredMergeFixture(fixture.project, fixture.branch, fixture.labels)
    branch = _branch(session, fixture, "Layered merge follow-up", "followup")
    second.branch = branch
    add = second.add
    labelled = {
        "tenant_id": fixture.project.tenant_id,
        "project_id": fixture.project.id,
        "project_branch_id": branch.id,
    }
    with selected_branch_scope(branch.id):
        new = session.get(Entity, named(fixture, "new"))
        keep = session.get(Entity, named(fixture, "keep"))
        edit = ensure_working_copy(session, new, resource_kind="entity", display_name="branch_new")
        edit.properties = {"tier": "followup"}
        session.add(edit)
        record_working_copy_change(session, edit, resource_kind="entity", display_name="branch_new")
        add(
            session,
            "followup_new_status",
            value_row(fixture, "status", "followup", entity=edit, project_branch_id=branch.id),
        )
        add(
            session,
            "followup_keep_score",
            value_row(fixture, "score", "9", entity=keep, project_branch_id=branch.id),
        )
        add(
            session,
            "followup_keep_profile",
            EntityProfile(
                **labelled, entity_id=keep.id, display_name="Keep", source_fingerprint="followup"
            ),
        )
        works_with = session.get(EntityRelationship, named(fixture, "works_with"))
        record_branch_deletion(
            session, works_with, resource_kind="relationship", display_name="works_with"
        )
        peer = session.get(Entity, named(fixture, "peer"))
        record_branch_deletion(session, peer, resource_kind="entity", display_name="branch_peer")
        created = add(
            session, "followup_entity", entity_row(fixture, "followup", project_branch_id=branch.id)
        )
        add(
            session,
            "followup_entity_status",
            value_row(fixture, "status", "created", entity=created, project_branch_id=branch.id),
        )
        _commit_everything(session, branch)
        session.commit()
    _label_working_copies(session, second)
    return second


__all__ = ["build_followup", "build_sibling", "named"]
