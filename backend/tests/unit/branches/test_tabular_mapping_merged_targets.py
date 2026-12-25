"""Relationship targets follow resolution merges to the surviving entity."""

import pytest
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    persist_effective_memberships,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.target_entities import (
    _load_relationship_target_entities,
)
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping


def _person(db_session: Session, project: Project, name: str, **kwargs) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        **kwargs,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def _revision(
    db_session: Session,
    project: Project,
    merges: list[tuple[Entity, Entity]],
    *,
    number: int = 1,
    parent: EntityGraphRevision | None = None,
) -> EntityGraphRevision:
    """Activate a revision whose deltas fold each (keeper, member) pair."""

    if parent is not None:
        parent.status = GRAPH_REVISION_INACTIVE
        db_session.add(parent)
        db_session.flush()
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=number,
        parent_revision_id=parent.id if parent is not None else None,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
        metadata_json={},
    )
    db_session.add(revision)
    db_session.flush()
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    for keeper, member in merges:
        db_session.add(
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=keeper.id,
                member_entity_id=member.id,
                membership_status="merged",
            )
        )
        member.archived_at = utcnow()
        db_session.add(member)
    db_session.flush()
    return revision


def _contribute(db_session: Session, project: Project, *, entity: Entity, name: str):
    table, mapping = source_mapping(
        db_session, project, entity_type="person", identity_columns=["athlete_key"]
    )
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add(run)
    db_session.flush()
    row_key = _row_key(table.id, {"athlete_key": name})
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_id=entity.id,
            row_key=row_key,
            identity_values={"athlete_key": name},
            updated_at=utcnow(),
        )
    )
    db_session.flush()
    return mapping, row_key


def _resolve(db_session: Session, project: Project, mapping, row_key: str) -> dict:
    return _load_relationship_target_entities(
        db_session,
        target_mapping=mapping,
        target_row_keys={row_key},
        tenant_id=project.tenant_id,
        project_id=project.id,
    )


@pytest.mark.parametrize("certified", [False, True], ids=["revision-deltas", "certified"])
def test_merged_member_target_resolves_to_canonical(
    db_session: Session, project: Project, certified: bool
) -> None:
    sheet_person = _person(db_session, project, "Lewis Barrow")
    roster_person = _person(db_session, project, "Lewis Barrow")
    mapping, row_key = _contribute(
        db_session, project, entity=sheet_person, name="lewis barrow|basketball"
    )
    revision = _revision(db_session, project, [(roster_person, sheet_person)])
    if certified:
        persist_effective_memberships(db_session, revision=revision)
    db_session.commit()

    resolved = _resolve(db_session, project, mapping, row_key)

    assert resolved[row_key].id == roster_person.id


def test_member_merged_again_in_a_child_revision_resolves_to_the_latest_canonical(
    db_session: Session, project: Project
) -> None:
    sheet_person = _person(db_session, project, "Orrin Talvane")
    intake_person = _person(db_session, project, "Orrin Talvane")
    roster_person = _person(db_session, project, "Orrin Talvane")
    mapping, row_key = _contribute(
        db_session, project, entity=sheet_person, name="orrin talvane|basketball"
    )
    first = _revision(db_session, project, [(intake_person, sheet_person)])
    _revision(
        db_session,
        project,
        [(roster_person, sheet_person), (roster_person, intake_person)],
        number=2,
        parent=first,
    )
    db_session.commit()

    resolved = _resolve(db_session, project, mapping, row_key)

    assert resolved[row_key].id == roster_person.id


def test_archived_canonical_and_unmerged_archive_stay_unresolved(
    db_session: Session, project: Project
) -> None:
    archived_alone = _person(db_session, project, "Gone Athlete", archived_at=utcnow())
    mapping, alone_key = _contribute(
        db_session, project, entity=archived_alone, name="gone athlete|football"
    )
    member = _person(db_session, project, "Lida Orns")
    keeper = _person(db_session, project, "Lida Orns")
    merged_mapping, merged_key = _contribute(
        db_session, project, entity=member, name="lida orns|basketball"
    )
    _revision(db_session, project, [(keeper, member)])
    keeper.archived_at = utcnow()
    db_session.add(keeper)
    db_session.commit()

    assert _resolve(db_session, project, mapping, alone_key) == {}
    assert _resolve(db_session, project, merged_mapping, merged_key) == {}


def test_merge_lookup_is_confined_to_the_projects_active_revision(
    db_session: Session, project: Project
) -> None:
    member = _person(db_session, project, "Zora Dell")
    keeper = _person(db_session, project, "Zora Dell")
    mapping, row_key = _contribute(db_session, project, entity=member, name="zora dell|volleyball")
    revision = _revision(db_session, project, [(keeper, member)])
    project.active_entity_graph_revision_id = None
    db_session.add(project)
    db_session.commit()

    assert _resolve(db_session, project, mapping, row_key) == {}

    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()
    assert _resolve(db_session, project, mapping, row_key)[row_key].id == keeper.id
