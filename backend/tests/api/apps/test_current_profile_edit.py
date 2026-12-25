"""Selected current edits preserve hidden cache state and current authority."""

import hashlib
import json
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.authz.builtin_roles import PROJECT_SCOPED_CAPABILITIES
from backend.core.authz.memo import authz_memo_scope
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.projects.members import ProjectMember
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_profiles import current_edit
from backend.modules.permissions.data_access.operation_requirements import set_rule_operations
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.modules.permissions.role_definitions import create_role, update_role
from backend.tests.api.access.test_data_access_operation_writes import (
    _clearance,
    _restriction,
    _target,
)
from backend.tests.api.branches.test_branch_entity_profile_writes import _branch
from backend.tests.support.database_roles import owner_role


def _protect_property(session, project, target, name="status"):
    key, source = _restriction(session, project, target, (name,))
    with owner_role(session):
        set_rule_operations(
            session,
            project.id,
            AssetKind.ENTITY,
            target.id,
            source,
            frozenset(),
            AccessRequirements(),
            {},
        )
        set_rule_properties(
            session,
            project.id,
            AssetKind.ENTITY,
            target.id,
            source,
            {name: AccessRequirements(markings=frozenset({key}))},
        )
        session.commit()
    return key, source


@pytest.mark.parametrize("branch", [False, True])
def test_unrelated_current_edit_preserves_hidden_overrides_and_cache_floor(
    admin_client,
    db_session,
    project,
    admin_user,
    branch,
):
    target = _target(db_session, project)
    seeded = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={
            "properties": {"status": "Private manual override", "note": "Earlier note"},
            "corrects": ["status", "note"],
        },
    )
    assert seeded.status_code == 200, seeded.text
    key, source = _protect_property(db_session, project, target)
    with owner_role(db_session):
        before = db_session.execute(
            text("SELECT user_overrides,access_tuple_id FROM entity_profiles WHERE entity_id=:e"),
            {"e": target.id},
        ).one()
    assert before.user_overrides["properties"]["status"] == "Private manual override"
    headers = {"X-Lodge-Branch-Id": str(_branch(db_session, project).id)} if branch else {}
    edited = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={
            "properties": {"note": "Allowed current note"},
            "corrects": ["note"],
        },
        headers=headers,
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["view"] == "current"
    assert edited.json()["properties"]["note"] == "Allowed current note"
    assert "Private manual override" not in edited.text
    assert "status" not in edited.json()["properties"]
    edited_id = uuid.UUID(edited.json()["entity_id"])
    assert (edited_id != target.id) is branch
    with owner_role(db_session):
        after = db_session.execute(
            text("SELECT user_overrides,access_tuple_id FROM entity_profiles WHERE entity_id=:e"),
            {"e": edited_id},
        ).one()
        assert after.user_overrides["properties"] == {
            "status": "Private manual override",
            "note": "Allowed current note",
        }
        assert after.access_tuple_id == before.access_tuple_id
        if branch:
            main = db_session.execute(
                text("SELECT user_overrides FROM entity_profiles WHERE entity_id=:e"),
                {"e": target.id},
            ).scalar_one()
            assert main["properties"]["note"] == "Earlier note"
    _clearance(db_session, project, admin_user, key, source)
    resumed = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={
            "properties": {"note": "After clearance"},
            "corrects": ["note"],
        },
        headers=headers,
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["properties"]["status"] == "Private manual override"


@pytest.mark.parametrize("when", ["before_fresh_resolution", "after_fresh_resolution"])
def test_primed_role_withdrawal_refuses_the_actual_current_edit(
    user_client,
    db_session,
    project,
    normal_user,
    admin_user,
    monkeypatch,
    when,
):
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    role = create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        key="current-editor-" + uuid.uuid4().hex,
        name="Current editor",
        capabilities=[
            "project.read",
            "asset.read.content",
            "ontology.data.read",
            "ontology.data.write",
        ],
        actor_capabilities=PROJECT_SCOPED_CAPABILITIES,
    )
    db_session.add(
        ProjectMember(
            project_id=project.id,
            tenant_id=project.tenant_id,
            user_id=normal_user.id,
            role_id=role.id,
        )
    )
    target = _target(db_session, project)
    db_session.commit()
    actor = AuthUser(
        user_id=str(normal_user.id),
        email=normal_user.email,
        display_name=normal_user.display_name,
        tenant_id=normal_user.tenant_id,
    )
    changed = False

    def withdraw():
        nonlocal changed
        with (
            principal_scope(AccessPrincipal("user", str(admin_user.id))),
            authz_memo_scope(),
            Session(db_session.get_bind()) as administrator,
        ):
            updated = update_role(
                administrator,
                role.id,
                tenant_id=project.tenant_id,
                capabilities={"project.read", "asset.read.content", "ontology.data.read"},
                actor_capabilities=PROJECT_SCOPED_CAPABILITIES,
            )
            assert updated is not None
            administrator.commit()
        changed = True

    if when == "before_fresh_resolution":
        original = current_edit._live_principal

        def live(session, user, *rest):
            withdraw()
            return original(session, user, *rest)

        monkeypatch.setattr(current_edit, "_live_principal", live)
    else:
        original_sign = current_edit.sign_auth_assertion

        def sign(audience, payload):
            withdraw()
            return original_sign(audience, payload)

        monkeypatch.setattr(current_edit, "sign_auth_assertion", sign)
    with principal_scope(AccessPrincipal("user", actor.user_id)), authz_memo_scope():
        assert resolve_project_authz(db_session, project.id, actor).can("ontology.data.write")
        refused = user_client.patch(
            f"/api/ontology/entities/{target.id}/profile",
            json={
                "properties": {"note": "Must not land"},
                "corrects": ["note"],
            },
        )
    assert changed
    assert refused.status_code == 404, refused.text
    db_session.rollback()
    db_session.expire_all()
    assert db_session.get(type(target), target.id).properties["note"] == "Original"


def _seed_protected(admin_client, db_session, project):
    target = _target(db_session, project)
    seeded = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={"properties": {"status": "Private manual override"}, "corrects": ["status"]},
    )
    assert seeded.status_code == 200, seeded.text
    _protect_property(db_session, project, target)
    return target


def _overrides(db_session, entity_id):
    with owner_role(db_session):
        return db_session.execute(
            text("SELECT user_overrides FROM entity_profiles WHERE entity_id=:e"),
            {"e": entity_id},
        ).scalar_one()["properties"]


def test_protected_field_edit_without_access_is_refused(admin_client, db_session, project):
    target = _seed_protected(admin_client, db_session, project)
    refused = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={"properties": {"status": "Overwrite"}, "corrects": ["status"]},
    )
    assert refused.status_code in (403, 404), refused.text
    assert "Private manual override" not in refused.text
    assert _overrides(db_session, target.id) == {"status": "Private manual override"}


def test_batch_edit_uses_the_current_receiver(admin_client, db_session, project):
    target = _seed_protected(admin_client, db_session, project)
    other = _target(db_session, project)
    response = admin_client.post(
        "/api/ontology/entities/profiles/batch",
        json={
            "items": [
                {
                    "entity_id": str(target.id),
                    "properties": {"note": "Batch note"},
                    "corrects": ["note"],
                },
                {
                    "entity_id": str(other.id),
                    "properties": {"note": "Other note"},
                    "corrects": ["note"],
                },
            ]
        },
    )
    assert response.status_code == 200, response.text
    assert [r["ok"] for r in response.json()["results"]] == [True, True], response.text
    assert "Private manual override" not in response.text
    assert _overrides(db_session, target.id) == {
        "status": "Private manual override",
        "note": "Batch note",
    }
    refused = admin_client.post(
        "/api/ontology/entities/profiles/batch",
        json={
            "items": [
                {
                    "entity_id": str(target.id),
                    "properties": {"status": "Overwrite"},
                    "corrects": ["status"],
                }
            ]
        },
    )
    assert refused.status_code == 200, refused.text
    assert refused.json()["results"][0]["ok"] is False
    assert "Private manual override" not in refused.text
    assert _overrides(db_session, target.id)["status"] == "Private manual override"


def _editor_client_actor(db_session, project, normal_user):
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    role = create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        key="current-editor-" + uuid.uuid4().hex,
        name="Current editor",
        capabilities=[
            "project.read",
            "asset.read.content",
            "ontology.data.read",
            "ontology.data.write",
        ],
        actor_capabilities=PROJECT_SCOPED_CAPABILITIES,
    )
    db_session.add(
        ProjectMember(
            project_id=project.id,
            tenant_id=project.tenant_id,
            user_id=normal_user.id,
            role_id=role.id,
        )
    )


@pytest.mark.parametrize("access_rule", [False, True])
def test_edit_response_never_echoes_protected_sibling(
    user_client, db_session, project, normal_user, access_rule
):
    """Selected edits never disclose a sibling protected by a canonical restriction."""
    _editor_client_actor(db_session, project, normal_user)
    target = _target(db_session, project)
    target.properties = {
        **target.properties,
        "ledger": "Sealed ledger value",
    }
    db_session.add(target)
    db_session.commit()
    _protect_property(db_session, project, target, "ledger")
    if access_rule:
        _protect_property(db_session, project, target)
    edited = user_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={"properties": {"note": "Allowed"}, "corrects": ["note"]},
    )
    assert edited.status_code == 200, edited.text
    if access_rule:
        assert edited.json()["view"] == "current"
        assert "status" not in edited.json()["properties"]
    assert edited.json()["properties"]["note"] == "Allowed"
    assert "Sealed ledger value" not in edited.text


@pytest.mark.parametrize("reason", ["protected_field", "authority", "patch_digest"])
def test_current_edit_receiver_rechecks_the_signed_command(
    admin_client, db_session, project, admin_user, reason
):
    target = _seed_protected(admin_client, db_session, project)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        claim = dict(
            db_session.scalar(
                text("SELECT lodge_current_profile_edit_context(:p,:e,NULL)"),
                {"p": project.id, "e": target.id},
            )
        )
        patch = json.dumps(
            {
                "properties": {
                    "status" if reason == "protected_field" else "note": "Must not land"
                },
                "updated_by": str(admin_user.id),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        claim.update(
            edit_actor=str(admin_user.id), patch_sha256=hashlib.sha256(patch.encode()).hexdigest()
        )
        if reason == "authority":
            claim["authority"] = "changed"
        if reason == "patch_digest":
            claim["patch_sha256"] = "changed"
        payload, signature = sign_auth_assertion("lodge-db:current-profile-edit", claim)
        with pytest.raises(DBAPIError) as refused, db_session.begin_nested():
            db_session.execute(
                text("SELECT lodge_patch_current_profile(:payload,:signature,:patch)"),
                {"payload": payload, "signature": signature, "patch": patch},
            )
        assert refused.value.orig.pgcode == "42501"
    assert _overrides(db_session, target.id)["status"] == "Private manual override"


def test_current_edit_preserves_the_complete_summary(admin_client, db_session, project):
    target = _target(db_session, project)
    summary = ("Complete operator context. " * 80).strip()
    response = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile", json={"summary": summary}
    )
    assert response.status_code == 200, response.text
    db_session.expire_all()
    assert db_session.get(type(target), target.id).context_summary == summary


def test_current_edit_context_describes_only_the_callers_own_credential(
    db_session, project, admin_user, normal_user
):
    from backend.models.access.api_keys import ApiKey

    target = _target(db_session, project)
    admin_user.tenant_id = project.tenant_id
    normal_user.tenant_id = project.tenant_id
    db_session.add_all([admin_user, normal_user])
    keys = {}
    with owner_role(db_session):
        for owner in (admin_user, normal_user):
            key = ApiKey(
                tenant_id=project.tenant_id,
                user_id=owner.id,
                name=f"Credential of {owner.id}",
                key_hash=hashlib.sha256(uuid.uuid4().bytes).hexdigest(),
                key_prefix=uuid.uuid4().hex[:12],
                created_by=owner.id,
                scopes=["write:entities"],
                project_ids=[str(project.id)],
            )
            db_session.add(key)
            db_session.flush()
            keys[owner.id] = key.id
        db_session.commit()
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        with pytest.raises(DBAPIError) as refused, db_session.begin_nested():
            db_session.scalar(
                text("SELECT lodge_current_profile_edit_context(:p,:e,:k)"),
                {"p": project.id, "e": target.id, "k": keys[normal_user.id]},
            )
        assert refused.value.orig.pgcode == "42501"
        own = db_session.scalar(
            text("SELECT lodge_current_profile_edit_context(:p,:e,:k)"),
            {"p": project.id, "e": target.id, "k": keys[admin_user.id]},
        )
    assert own["key_facts"]["user_id"] == str(admin_user.id)


def test_a_hidden_current_edit_is_ledgered_and_the_ledger_folds_to_the_cache(
    admin_client, db_session, project
):
    from backend.modules.ontology.entity_ledger.fold import fold_user_overrides
    from backend.modules.ontology.entity_ledger.store import load_ledger_rows

    target = _target(db_session, project)
    seeded = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={
            "properties": {"status": "Private", "note": "Earlier"},
            "corrects": ["status", "note"],
        },
    )
    assert seeded.status_code == 200, seeded.text
    _protect_property(db_session, project, target)
    edited = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={"properties": {"note": "Current"}, "corrects": ["note"]},
    )
    assert edited.status_code == 200, edited.text
    with owner_role(db_session):
        overrides = db_session.execute(
            text("SELECT user_overrides FROM entity_profiles WHERE entity_id=:e"), {"e": target.id}
        ).scalar_one()
        ledger = load_ledger_rows(db_session, [target])[target.id]
    assert overrides["properties"]["note"] == "Current"
    assert fold_user_overrides(ledger) == overrides
