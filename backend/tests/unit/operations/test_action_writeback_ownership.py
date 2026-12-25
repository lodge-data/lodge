"""Three writers, three owners: source, action writeback, human override."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_profiles.ownership import (
    action_owned_properties_by_entity,
    apply_action_writeback,
    reapply_ownership_overlay,
)
from backend.modules.ontology.entity_profiles.service import (
    update_entity_profile_overrides,
)
from backend.modules.ontology.timeseries.native_shadow import SHADOW_MARKER

pytestmark = pytest.mark.unit


def _entity(session: Session, project: Project, name: str = "Grace Church") -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="church",
        canonical_name=name,
        properties={"revenue": 100},
    )
    session.add(entity)
    session.flush()
    return entity


def test_an_action_write_is_recorded_with_per_field_provenance(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    entity = _entity(db_session, project)
    written = apply_action_writeback(
        db_session,
        entity,
        authority="system",
        properties={"review_status": "approved"},
        actor_id=admin_user.id,
        operation_run_id=None,
    )
    db_session.flush()

    profile = written.profile
    assert profile is not None
    assert written.not_applied == {}
    assert profile.action_writeback["properties"] == {"review_status": "approved"}
    provenance = profile.action_writeback["provenance"]["review_status"]
    assert provenance["actor_id"] == str(admin_user.id)
    assert provenance["written_at"]
    # Still readable through the entity, which every read path goes through.
    assert entity.properties["review_status"] == "approved"
    # Source properties are untouched.
    assert entity.properties["revenue"] == 100


def test_an_action_cannot_overwrite_a_human_override(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    """A person's correction outranks an automation, and the attempt is logged.

    An operation that re-derives a field must not quietly undo an edit someone
    made by hand. Recording the suppressed attempt keeps the operation honest
    without letting it win.
    """
    entity = _entity(db_session, project)
    update_entity_profile_overrides(
        db_session,
        entity,
        authority="system",
        actor_id=admin_user.id,
        properties={"review_status": "rejected by a human"},
    )
    db_session.flush()

    written = apply_action_writeback(
        db_session,
        entity,
        authority="system",
        properties={"review_status": "approved"},
        actor_id=admin_user.id,
        operation_run_id=None,
    )
    db_session.flush()

    assert entity.properties["review_status"] == "rejected by a human"
    profile = written.profile
    assert profile is not None
    assert written.not_applied == {"review_status": "hand_edit"}
    # The action value is still recorded, just not projected. Discarding it
    # would mean lifting the override later resurrected whatever older value
    # happened to be lying around instead of the latest governed write.
    assert profile.action_writeback["properties"]["review_status"] == "approved"
    assert profile.action_writeback["provenance"]["review_status"]["suppressed_by_user_override"]


def test_action_owned_keys_are_reported_for_the_materialization_purge(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    """Materialization cleanup deletes keys no mapping declares.

    An operation-written field is declared by the operation instead. Without
    this it was purged on the next materialization run -- silently deleting
    the operational decision it represented.
    """
    entity = _entity(db_session, project)
    apply_action_writeback(
        db_session,
        entity,
        authority="system",
        properties={"review_status": "approved", "assigned_to": "ops"},
        actor_id=admin_user.id,
        operation_run_id=None,
    )
    db_session.flush()

    owned = action_owned_properties_by_entity(db_session, [entity.id])
    assert set(owned[entity.id]) == {"review_status", "assigned_to"}
    # A source-owned key is not claimed by the action layer.
    assert "revenue" not in owned[entity.id]

    # Ownership is per entity: a sibling that never had the key does not
    # inherit it and must not keep a stale copy alive.
    sibling = _entity(db_session, project, "Second Church")
    db_session.flush()
    owned_pair = action_owned_properties_by_entity(db_session, [entity.id, sibling.id])
    assert owned_pair.get(sibling.id, {}) == {}


def test_a_source_write_cannot_overwrite_an_action_value(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    """The clobber this whole layer exists to stop.

    Materialization merges source properties over ``Entity.properties``, so a
    key a mapping also declares took the source value and the operation's
    decision was gone. Excluding it from the purge does not help -- the purge
    only removes *undeclared* keys. Precedence has to be re-asserted.
    """
    entity = _entity(db_session, project)
    apply_action_writeback(
        db_session,
        entity,
        authority="system",
        properties={"revenue": 999},
        actor_id=admin_user.id,
        operation_run_id=None,
    )
    db_session.flush()
    assert entity.properties["revenue"] == 999

    # A materialization run merges the source value back over it.
    entity.properties = {**dict(entity.properties or {}), "revenue": 100}
    db_session.add(entity)
    db_session.flush()

    reapply_ownership_overlay(db_session, [entity])
    db_session.flush()
    assert entity.properties["revenue"] == 999


def test_a_value_shown_from_dated_history_outlives_an_older_layer_value(
    db_session: Session, project: Project
) -> None:
    entity = _entity(db_session, project)
    apply_action_writeback(
        db_session,
        entity,
        properties={"rate": 10},
        authority="system",
        actor_id=None,
        operation_run_id=uuid.uuid4(),
    )
    entity.properties = {**entity.properties, "rate": 12, SHADOW_MARKER: ["rate"]}
    db_session.add(entity)
    db_session.flush()

    reapply_ownership_overlay(db_session, [entity])

    assert entity.properties["rate"] == 12


def test_lifting_a_human_override_reveals_the_latest_action_value(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    """Suppression is about the projection, not about the write."""
    entity = _entity(db_session, project)
    update_entity_profile_overrides(
        db_session,
        entity,
        authority="system",
        actor_id=admin_user.id,
        properties={"review_status": "human says no"},
    )
    apply_action_writeback(
        db_session,
        entity,
        authority="system",
        properties={"review_status": "latest governed value"},
        actor_id=admin_user.id,
        operation_run_id=None,
    )
    db_session.flush()
    assert entity.properties["review_status"] == "human says no"

    # The person withdraws their override.
    from backend.modules.ontology.entity_profiles.service import get_entity_profile

    profile = get_entity_profile(db_session, entity.id)
    overrides = dict(profile.user_overrides or {})
    overrides["properties"] = {}
    profile.user_overrides = overrides
    db_session.add(profile)
    db_session.flush()

    reapply_ownership_overlay(db_session, [entity])
    db_session.flush()
    assert entity.properties["review_status"] == "latest governed value"


def test_an_action_write_lands_in_canonical_property_provenance(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
) -> None:
    """The action write appears in the repo's provenance table, not only JSONB.

    Profile JSONB answers "what did this operation write". Only a row here
    puts the answer in the provenance queries every other writer's fields
    already appear in, so "who last set this and why" reads the same
    regardless of which of the three writers set it.
    """
    from backend.core.ontology.provenance import properties as provenance
    from backend.models.knowledge.ontology_property_provenance import (
        OntologyPropertyProvenance,
    )
    from backend.modules.assets import AssetKind
    from backend.modules.ontology.projection.contract import start_projection_run

    invalidations = []
    invalidate = provenance._invalidate_entity_profile

    def count_invalidation(*args, **kwargs):
        invalidations.append(kwargs["entity_id"])
        return invalidate(*args, **kwargs)

    monkeypatch.setattr(provenance, "_invalidate_entity_profile", count_invalidation)
    entity = _entity(db_session, project)
    run_id = __import__("uuid").uuid4()
    _projection_run, envelope = start_projection_run(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=AssetKind.ONTOLOGY_OPERATION,
        source_asset_id=run_id,
        source_locator={"kind": "ontology_operation", "operation_run_id": str(run_id)},
        trigger_kind="ontology_operation",
        projector_id="ontology_operation:test",
        write_scope=f"ontology_operation:{run_id}",
        actor_id=admin_user.id,
    )

    apply_action_writeback(
        db_session,
        entity,
        authority="system",
        properties={"review_status": "approved", "review_note": "Checked against video"},
        actor_id=admin_user.id,
        operation_run_id=run_id,
        projection_envelope=envelope,
    )
    db_session.flush()

    assert invalidations == [entity.id]
    all_rows = db_session.exec(
        select(OntologyPropertyProvenance)
        .where(OntologyPropertyProvenance.entity_id == entity.id)
        .where(OntologyPropertyProvenance.source_id == run_id)
    ).all()
    assert {row.property_name for row in all_rows} == {"review_status", "review_note"}

    rows = db_session.exec(
        select(OntologyPropertyProvenance)
        .where(OntologyPropertyProvenance.entity_id == entity.id)
        .where(OntologyPropertyProvenance.property_name == "review_status")
    ).all()
    assert len(rows) == 1
    row = rows[0]
    assert row.project_id == project.id
    assert row.tenant_id == project.tenant_id
    assert row.source_kind == AssetKind.ONTOLOGY_OPERATION.value
    assert row.source_id == run_id
    assert row.value_type == "string"
    assert row.value_fingerprint
    assert row.emitter["id"] == str(run_id)
    assert row.emitter["kind"] == "ontology_operation_run"
    # A consumer must be able to tell which layer wrote this and whether it is
    # the value currently in force.
    assert row.emitter["ownership_layer"] == "action"
    assert row.emitter["actor_id"] == str(admin_user.id)
    assert row.emitter["suppressed_by_user_override"] is False
    assert row.projection_run_id == _projection_run.id
    assert row.project_branch_id is None


def _operational_entity(session: Session, project: Project) -> Entity:
    """An entity whose type is in a lifecycle, so its changes are worth announcing."""
    if not session.exec(
        select(EntityTypeDefinition).where(EntityTypeDefinition.name == "message_draft")
    ).first():
        session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="message_draft",
                display_name="Message Draft",
                stratum=STRATUM_OPERATIONAL,
                operational_config={
                    "enabled": True,
                    "initial_state": "drafting",
                    "states": [{"name": "drafting", "display_name": "Drafting"}],
                },
            )
        )
        session.flush()
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="message_draft",
        canonical_name="Outreach draft",
        properties={},
    )
    session.add(entity)
    session.flush()
    return entity


def _property_changed_events(session: Session, entity: Entity) -> list[DomainEvent]:
    return list(
        session.exec(
            select(DomainEvent).where(
                DomainEvent.verb == "ontology.object.property_changed",
                DomainEvent.asset_id == entity.id,
            )
        ).all()
    )


def test_an_action_write_announces_property_changed(db_session: Session, project: Project) -> None:
    """The verb and the trigger both existed; nothing emitted it until now.

    Without this emitter a ``property_changed`` rule is configurable, savable,
    and permanently dead.
    """
    entity = _operational_entity(db_session, project)
    apply_action_writeback(
        db_session,
        entity,
        authority="system",
        properties={"reply_received_at": "2026-08-09T12:00:00+00:00"},
        actor_id=None,
        operation_run_id=None,
    )
    db_session.flush()

    events = _property_changed_events(db_session, entity)
    assert len(events) == 1
    assert events[0].payload["changed"] == ["reply_received_at"]


def test_rewriting_the_same_value_announces_nothing(db_session: Session, project: Project) -> None:
    """The correlation sweep re-reads the same rows every 5 minutes.

    Announcing an unchanged value would wake every property_changed rule on
    every pass, which is a firehose rather than an event.
    """
    entity = _operational_entity(db_session, project)
    for _ in range(3):
        apply_action_writeback(
            db_session,
            entity,
            authority="system",
            properties={"reply_received_at": "2026-08-09T12:00:00+00:00"},
            actor_id=None,
            operation_run_id=None,
        )
        db_session.flush()

    assert len(_property_changed_events(db_session, entity)) == 1


def test_a_non_operational_entity_announces_nothing(db_session: Session, project: Project) -> None:
    """Every entity changes properties during materialization.

    Only objects in a lifecycle are worth announcing; the rest would drown the
    dispatcher in events no rule is watching.
    """
    entity = _entity(db_session, project)
    apply_action_writeback(
        db_session,
        entity,
        authority="system",
        properties={"review_status": "approved"},
        actor_id=None,
        operation_run_id=None,
    )
    db_session.flush()

    assert _property_changed_events(db_session, entity) == []
