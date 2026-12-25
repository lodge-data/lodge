"""The email_draft -> "Outreach" operational-object definition pass.

Exercises the idempotent, project-scoped definition script that collapses the
two email types into one Outreach object: it makes ``email_draft`` present as
"Outreach" with the full delivery lifecycle and the folded sent-record fields,
and deprecates ``email_touch`` without deleting its rows. Runs against the shared
rolled-back throwaway DB via the ``project`` fixture instead of the fixed
production project id."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_type
from backend.scripts.integrations.outreach_object_definition import (
    DISPLAY_NAME,
    FOLDED_PROPERTIES,
    desired_operational_config,
    desired_properties,
)
from backend.scripts.integrations.outreach_object_definition import (
    apply as apply_definition,
)


def _email_draft(
    session: Session,
    project: Project,
    *,
    operational_config: dict[str, Any] | None = None,
    properties: list[dict[str, Any]] | None = None,
    display_name: str = "Email draft",
) -> EntityTypeDefinition:
    row = EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="email_draft",
        display_name=display_name,
        stratum="operational",
        operational_config=operational_config
        if operational_config is not None
        else {
            "enabled": True,
            "initial_state": "drafted",
            "states": [
                {"name": "drafted", "display_name": "Drafted"},
                {"name": "needs_review", "display_name": "Needs review"},
                {"name": "needs_revision", "display_name": "Needs revision"},
                {"name": "sent", "display_name": "Sent"},
            ],
        },
        properties=properties if properties is not None else [],
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _email_touch(session: Session, project: Project) -> EntityTypeDefinition:
    row = EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="email_touch",
        display_name="Email touch",
        stratum="operational",
        properties=[{"name": "provider_message_id", "type": "string"}],
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


# ---------------------------------------------------------------------------
# Merge helpers
# ---------------------------------------------------------------------------


def test_desired_operational_config_appends_lifecycle_and_preserves_extras() -> None:
    current = {
        "enabled": True,
        "initial_state": "drafted",
        "states": [
            {"name": "drafted", "display_name": "Drafted"},
            {"name": "needs_review", "display_name": "Needs review"},
            {"name": "sent", "display_name": "Sent"},
        ],
    }
    desired = desired_operational_config(current)
    names = [state["name"] for state in desired["states"]]
    # The pre-existing states (incl. needs_review) are kept, verbatim and first.
    assert names[:3] == ["drafted", "needs_review", "sent"]
    # The missing lifecycle states are appended (drafted/sent already present).
    assert set(names) == {"drafted", "needs_review", "sent", "approved", "replied", "bounced"}
    assert desired["initial_state"] == "drafted"
    assert desired["enabled"] is True
    # Idempotent: feeding the result back changes nothing.
    assert desired_operational_config(desired) == desired


def test_desired_operational_config_defaults_initial_state_and_enables() -> None:
    desired = desired_operational_config({"states": [{"name": "drafted"}]})
    assert desired["enabled"] is True
    assert desired["initial_state"] == "drafted"


def test_desired_properties_folds_sent_record_fields_by_name() -> None:
    current = [{"name": "subject", "type": "string"}]
    desired = desired_properties(current)
    names = [prop["name"] for prop in desired]
    assert names[0] == "subject"  # existing kept first
    for folded in FOLDED_PROPERTIES:
        assert folded["name"] in names
    # Idempotent: an already-folded list is unchanged.
    assert desired_properties(desired) == desired


# ---------------------------------------------------------------------------
# The definition pass
# ---------------------------------------------------------------------------


def test_apply_makes_draft_the_outreach_object_and_deprecates_touch(
    db_session: Session, project: Project
) -> None:
    draft = _email_draft(db_session, project)
    touch = _email_touch(db_session, project)

    plan = apply_definition(db_session, project, do_write=True)
    db_session.commit()

    assert plan["applied"] is True
    db_session.refresh(draft)
    # email_draft is now presented as "Outreach" (the internal name is unchanged).
    assert draft.name == "email_draft"
    assert draft.display_name == DISPLAY_NAME
    # The full lifecycle is present; the pre-existing needs_review/needs_revision
    # are preserved.
    state_names = {state["name"] for state in draft.operational_config["states"]}
    assert {"drafted", "approved", "sent", "replied", "bounced"} <= state_names
    assert {"needs_review", "needs_revision"} <= state_names
    assert draft.operational_config["initial_state"] == "drafted"
    assert draft.operational_config["enabled"] is True
    # The sent-record fields are folded on as typed properties.
    prop_names = {prop["name"] for prop in draft.properties}
    assert {"provider_message_id", "sent_at", "reply_summary", "bounce_reason"} <= prop_names
    # email_touch is deprecated (no new touches), the row itself is left intact.
    db_session.refresh(touch)
    assert touch.deprecated_at is not None


def test_apply_is_idempotent(db_session: Session, project: Project) -> None:
    _email_draft(db_session, project)
    _email_touch(db_session, project)

    first = apply_definition(db_session, project, do_write=True)
    db_session.commit()
    assert first["applied"] is True
    assert first["already_current"] is False

    second = apply_definition(db_session, project, do_write=True)
    assert second["already_current"] is True
    assert second["applied"] is False


def test_check_writes_nothing(db_session: Session, project: Project) -> None:
    draft = _email_draft(db_session, project)
    touch = _email_touch(db_session, project)

    plan = apply_definition(db_session, project, do_write=False)
    assert plan["already_current"] is False
    assert plan["applied"] is False
    db_session.refresh(draft)
    db_session.refresh(touch)
    # Dry run left both types untouched.
    assert draft.display_name == "Email draft"
    assert touch.deprecated_at is None


def test_existing_touch_rows_are_left_intact(
    db_session: Session, project: Project
) -> None:
    _email_draft(db_session, project)
    _email_touch(db_session, project)
    # A handful of pre-existing touch entities (the 0-6 the task describes).
    touch_ids = []
    for i in range(3):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="email_touch",
            canonical_name=f"touch-{i}",
            properties={"provider_message_id": f"msg-{i}"},
        )
        db_session.add(entity)
        db_session.commit()
        db_session.refresh(entity)
        touch_ids.append(entity.id)

    apply_definition(db_session, project, do_write=True)
    db_session.commit()

    # Deprecation hides the type but never deletes rows.
    survivors = list(
        db_session.exec(
            select(Entity).where(col(Entity.entity_type) == "email_touch")
        ).all()
    )
    assert {row.id for row in survivors} == set(touch_ids)


def test_missing_draft_reported_gracefully(
    db_session: Session, project: Project
) -> None:
    result = apply_definition(db_session, project, do_write=True)
    assert result["status"] == "email_draft_not_found"


def test_full_lifecycle_still_supports_the_send_contract(
    db_session: Session, project: Project, admin_user
) -> None:
    """The send's drafted -> sent contract validates against the upgraded type.

    ``create_operation_type`` validates ``allowed_source_states`` and
    ``resulting_state`` against the target type's declared states, so this
    proves extending the lifecycle did not break the governed send."""
    _email_draft(db_session, project)
    apply_definition(db_session, project, do_write=True)
    db_session.commit()

    op = create_operation_type(
        db_session,
        project=project,
        name="send_approved_email",
        display_name="Send approved email",
        target_entity_type="email_draft",
        allowed_source_states=["drafted"],
        resulting_state="sent",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="email",
        adapter_config={"from_address": "outreach@diocese.org"},
        actor_id=admin_user.id,
    )
    assert op.allowed_source_states == ["drafted"]
    assert op.resulting_state == "sent"
