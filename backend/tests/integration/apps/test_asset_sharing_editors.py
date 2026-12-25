"""Item editors narrow who may change an item without narrowing who may open it."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.modules.assets import AssetKind
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access import sharing
from backend.modules.permissions.data_access.operation_requirements import denied_operations
from backend.modules.permissions.role_definitions import seed_builtin_roles
from backend.tests.integration.apps.test_asset_sharing import _asset, _drain, _save, _state
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def _person(owner_engine, f) -> AccessPrincipal:
    with Session(owner_engine) as session:
        user = User(
            tenant_id=f.tenant,
            email=f"intern-{uuid.uuid4().hex}@example.test",
            display_name="Intern",
        )
        session.add(user)
        session.flush()
        # Records are readable only through a project role.
        seed_builtin_roles(session, tenant_id=f.tenant)
        add_member(session, project_id=f.project, user_id=user.id, role="editor")
        session.commit()
        return AccessPrincipal("user", str(user.id))


def _denied(engine, f, principal, asset, operation) -> bool:
    with tenant_scope(f.tenant), principal_scope(principal), Session(engine) as session:
        return "" in denied_operations(
            session, f.project, AssetKind.ENTITY, [asset], operation
        ).get(asset, frozenset())


def _recipient(principal, role):
    return {"principal_kind": "user", "principal_id": principal.principal_id, "role": role}


def test_project_view_names_editors_and_leaves_reading_open(
    engine, owner_engine, access_fixture, monkeypatch
):
    f = access_fixture
    intern = _person(owner_engine, f)
    asset = _asset(owner_engine, f)
    initial = _state(engine, f, asset)
    assert initial["general_access"] == "project_edit" and not initial["edit_restricted"]
    assert not _denied(engine, f, intern, asset, "write")

    saved = _save(
        engine,
        f,
        asset,
        initial,
        [_recipient(f.principal, "editor")],
        general_access="project_view",
    )
    assert saved["general_access"] == "project_view"
    assert not saved["restricted"] and saved["edit_restricted"]
    assert [(r["principal_id"], r["role"]) for r in saved["recipients"]] == [
        (f.principal.principal_id, "editor")
    ]
    assert _denied(engine, f, f.principal, asset, "write"), (
        "Saving cannot invent an editor grant before the sharing job applies it"
    )
    _drain(owner_engine, monkeypatch)
    assert not _denied(engine, f, f.principal, asset, "write")
    assert _denied(engine, f, intern, asset, "write")
    assert not _denied(engine, f, intern, asset, "read")
    assert not _denied(engine, f, intern, asset, "agent"), "Only editing is narrowed"

    reopened = _save(engine, f, asset, _state(engine, f, asset), [], general_access="project_edit")
    assert reopened["general_access"] == "project_edit" and not reopened["recipients"]
    assert not _denied(engine, f, intern, asset, "write")


def test_restricted_viewers_open_but_only_editors_change(
    engine, owner_engine, access_fixture, monkeypatch
):
    f = access_fixture
    intern = _person(owner_engine, f)
    asset = _asset(owner_engine, f)
    saved = _save(
        engine,
        f,
        asset,
        _state(engine, f, asset),
        [_recipient(f.principal, "editor"), _recipient(intern, "viewer")],
    )
    assert saved["restricted"] and saved["edit_restricted"]
    assert {r["principal_id"]: r["role"] for r in saved["recipients"]} == {
        f.principal.principal_id: "editor",
        intern.principal_id: "viewer",
    }
    _drain(owner_engine, monkeypatch)
    assert not _denied(engine, f, f.principal, asset, "write")
    assert _denied(engine, f, intern, asset, "write")

    promoted = _save(
        engine,
        f,
        asset,
        _state(engine, f, asset),
        [_recipient(f.principal, "editor"), _recipient(intern, "editor")],
    )
    assert {r["role"] for r in promoted["recipients"]} == {"editor"}
    _drain(owner_engine, monkeypatch)
    assert not _denied(engine, f, intern, asset, "write")


def test_copies_do_not_inherit_the_original_items_editors(
    engine, owner_engine, access_fixture, monkeypatch
):
    f = access_fixture
    intern = _person(owner_engine, f)
    asset, copy = _asset(owner_engine, f), _asset(owner_engine, f)
    _save(
        engine,
        f,
        asset,
        _state(engine, f, asset),
        [_recipient(f.principal, "editor")],
        general_access="project_view",
    )
    _drain(owner_engine, monkeypatch)
    with Session(owner_engine) as session:
        session.execute(
            text("SELECT lodge_private.copy_access_operations(:p,'entity',:s,:t)"),
            {"p": f.project, "s": asset, "t": copy},
        )
        session.commit()
    assert _denied(engine, f, intern, asset, "write")
    assert not _denied(engine, f, intern, copy, "write"), (
        "A copy belongs to whoever made it; the original's editors do not travel"
    )


def test_editor_choices_are_validated(engine, owner_engine, access_fixture):
    f = access_fixture
    asset = _asset(owner_engine, f)
    state = _state(engine, f, asset)
    for access, recipients in (
        ("project_edit", [_recipient(f.principal, "editor")]),
        ("project_view", [_recipient(f.principal, "viewer")]),
        ("restricted", [_recipient(f.principal, "owner")]),
        ("restricted", [_recipient(f.principal, "viewer"), _recipient(f.principal, "editor")]),
        ("everyone", []),
    ):
        with pytest.raises(DBAPIError):
            _save(engine, f, asset, state, recipients, general_access=access)


def test_editor_rules_cannot_be_relabelled(engine, owner_engine, access_fixture, monkeypatch):
    f = access_fixture
    intern = _person(owner_engine, f)
    asset = _asset(owner_engine, f)
    _save(
        engine,
        f,
        asset,
        _state(engine, f, asset),
        [_recipient(f.principal, "editor")],
        general_access="project_view",
    )
    with Session(owner_engine) as session:
        rule = session.execute(
            text(
                "SELECT id,managed_for FROM access_rules WHERE project_id=:p "
                "AND managed_for LIKE :pattern"
            ),
            {"p": f.project, "pattern": "sharing:%:edit"},
        ).one()
        with pytest.raises(DBAPIError):
            session.execute(
                text("UPDATE access_rules SET managed_for=:m WHERE id=:id"),
                {"id": rule.id, "m": rule.managed_for.removesuffix(":edit")},
            )
        session.rollback()
        with pytest.raises(DBAPIError):
            session.execute(
                text(
                    "UPDATE access_rules SET managed_for=:m, definition=jsonb_set(definition,"
                    "'{selector,principal_id}',to_jsonb(CAST(:who AS text))) WHERE id=:id"
                ),
                {"id": rule.id, "m": rule.managed_for, "who": intern.principal_id},
            )
        session.rollback()


def _pipeline(owner_engine, f):
    from backend.models.automation import Function
    from backend.models.pipelines import (
        ManagedPipelineDefinition,
        ManagedPipelineNode,
        ManagedPipelineTrigger,
    )

    with Session(owner_engine) as session:
        function = Function(
            project_id=f.project,
            tenant_id=f.tenant,
            name=f"Score {uuid.uuid4().hex[:6]}",
            source_code="def run(context):\n    return {'outputs': []}\n",
            created_by=uuid.UUID(f.principal.principal_id),
            package_requirements=[],
        )
        session.add(function)
        session.flush()
        function_id = function.id
        definition = ManagedPipelineDefinition(
            project_id=f.project, tenant_id=f.tenant, name=f"Possessions {uuid.uuid4().hex[:6]}"
        )
        session.add(definition)
        session.flush()
        session.add(
            ManagedPipelineNode(
                definition_id=definition.id,
                project_id=f.project,
                tenant_id=f.tenant,
                node_key="score",
                node_type="function_run",
                display_name="Score",
                config={"function_id": str(function_id)},
            )
        )
        trigger = ManagedPipelineTrigger(
            definition_id=definition.id,
            project_id=f.project,
            tenant_id=f.tenant,
            trigger_key="upload",
            trigger_type="webhook",
            display_name="Upload",
            config={"allow_app_runs": True},
        )
        session.add(trigger)
        session.commit()
        return definition.id, trigger.id, function_id


def _save_kind(engine, f, kind, asset, recipients, general_access):
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        state = sharing.sharing_state(
            session, f.project, kind, asset, uuid.UUID(f.principal.principal_id)
        )
        result = sharing.update_sharing(
            session,
            f.project,
            kind,
            asset,
            uuid.UUID(f.principal.principal_id),
            expected_revision=state["revision"],
            general_access=general_access,
            recipients=recipients,
        )
        session.commit()
        return result


def test_protected_pipeline_guards_its_design_and_functions_but_not_its_bookkeeping(
    engine, owner_engine, access_fixture, monkeypatch
):
    f = access_fixture
    intern = _person(owner_engine, f)
    definition, trigger, function_id = _pipeline(owner_engine, f)
    _save_kind(
        engine,
        f,
        "workflow_automation",
        definition,
        [_recipient(f.principal, "editor")],
        "project_view",
    )
    _drain(owner_engine, monkeypatch)

    def blocked(principal):
        with tenant_scope(f.tenant), principal_scope(principal), Session(engine) as session:
            return session.scalar(
                text("SELECT lodge_function_edit_blocked(:p,:fn)"),
                {"p": f.project, "fn": function_id},
            )

    assert blocked(intern) is True
    assert blocked(f.principal) is False
    with tenant_scope(uuid.uuid4()), principal_scope(intern), Session(engine) as session:
        with pytest.raises(DBAPIError, match="function is not available"):
            session.scalar(
                text("SELECT lodge_function_edit_blocked(:p,:fn)"),
                {"p": f.project, "fn": function_id},
            )

    with tenant_scope(f.tenant), principal_scope(intern), Session(engine) as session:
        fired = session.execute(
            text("UPDATE managed_pipeline_triggers SET last_fire_at=now() WHERE id=:id"),
            {"id": trigger},
        )
        assert fired.rowcount == 1, "Recording a run's fire time is use, not an edit"
        session.commit()
    with tenant_scope(f.tenant), principal_scope(intern), Session(engine) as session:
        with pytest.raises(DBAPIError, match="Only this pipeline's editors"):
            session.execute(
                text("UPDATE managed_pipeline_triggers SET config='{}'::jsonb WHERE id=:id"),
                {"id": trigger},
            )
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        changed = session.execute(
            text("UPDATE managed_pipeline_triggers SET config='{}'::jsonb WHERE id=:id"),
            {"id": trigger},
        )
        assert changed.rowcount == 1
        session.commit()


def test_project_wide_revocation_keeps_current_named_editors_only(
    engine, owner_engine, access_fixture, monkeypatch
):
    f = access_fixture
    leaver = _person(owner_engine, f)
    asset = _asset(owner_engine, f)
    _save(
        engine,
        f,
        asset,
        _state(engine, f, asset),
        [_recipient(f.principal, "editor"), _recipient(leaver, "editor")],
        general_access="project_view",
    )
    _drain(owner_engine, monkeypatch)
    assert not _denied(engine, f, leaver, asset, "write")

    with Session(owner_engine) as session:
        # The leaver is deactivated without the per-person trigger path, then a
        # project-wide revocation runs, as any group or record change causes.
        session.execute(
            text("UPDATE users SET is_active=false WHERE id=:id"),
            {"id": leaver.principal_id},
        )
        session.execute(text("SELECT lodge_private.revoke_rule_grants(:p)"), {"p": f.project})
        session.commit()

    assert not _denied(engine, f, f.principal, asset, "write"), (
        "A current named editor keeps editing while the project refresh is pending"
    )
    assert _denied(engine, f, leaver, asset, "write"), (
        "A deactivated editor loses the grant at once"
    )


def test_an_edit_refusal_never_discloses_an_item_the_caller_cannot_open(
    engine, owner_engine, access_fixture, monkeypatch
):
    from fastapi import HTTPException

    from backend.core.auth.asset_capability import EDITORS_ONLY, require_assets_write

    f = access_fixture
    viewer = _person(owner_engine, f)
    outsider = _person(owner_engine, f)
    asset = _asset(owner_engine, f)
    _save(
        engine,
        f,
        asset,
        _state(engine, f, asset),
        [_recipient(f.principal, "editor"), _recipient(viewer, "viewer")],
    )
    _drain(owner_engine, monkeypatch)

    def refusal(principal) -> HTTPException:
        with tenant_scope(f.tenant), principal_scope(principal), Session(engine) as session:
            with pytest.raises(HTTPException) as refused:
                require_assets_write(
                    session, project_id=f.project, asset_kind=AssetKind.ENTITY, asset_ids=[asset]
                )
            return refused.value

    # Someone who can open the item hears why they cannot change it.
    seen = refusal(viewer)
    assert (seen.status_code, seen.detail) == (403, EDITORS_ONLY)
    # Someone it is hidden from learns nothing about it.
    hidden = refusal(outsider)
    assert (hidden.status_code, hidden.detail) == (404, "Asset not found")
