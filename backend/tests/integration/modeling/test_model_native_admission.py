"""Saved native intent cannot be replayed through a narrower caller or another root."""

import uuid
from contextlib import ExitStack
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.agent.model_admission import (
    agent_model_admission_scope,
    save_native_model_admission,
)
from backend.core.auth.api_key_origin import api_key_origin_scope
from backend.core.auth.request_identity import verified_http_caller
from backend.core.middleware.principal_context import (
    AccessPrincipal,
    principal_scope,
    request_principal_scope,
)
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.communications.conversations import (
    NATIVE_MODEL_ADMISSIONS_KEY,
    Conversation,
    Message,
)
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.identity_resolution.model_delegation import (
    current_native_model_actor,
)
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.integration.access.test_model_snapshot_access import (
    access_fixture as access_fixture,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    native_storage as native_storage,
)
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access
from backend.tests.support.entity_encoder_access import native_person
from backend.tests.support.model_admission_cases import model_admission_case as model_admission_case

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


def _actor(case, **overrides):
    f = case.f
    args = {
        "project_id": f.world.f.project,
        "caller": f.caller.model_copy(deep=True),
        "admission": case.admission,
        "conversation_id": case.conversation_id,
        **overrides,
    }
    with (
        tenant_scope(f.world.f.tenant),
        principal_scope(AccessPrincipal(args["caller"].principal_kind, args["caller"].user_id)),
        agent_model_admission_scope(case.factory, **args),
        Session(f.world.owner_engine) as reader,
    ):
        return current_native_model_actor(reader, args["project_id"])


def test_exact_saved_native_root_and_main_intent_inheritance(model_admission_case):
    case = model_admission_case
    assert _actor(case) == case.f.requester
    with selected_branch_scope(uuid.uuid4()):
        assert _actor(case) == case.f.requester


@pytest.mark.parametrize(
    "change",
    [
        {"granted_scopes": []},
        {"granted_project_ids": []},
        {"public_app_viewer": True},
        {"principal_kind": "service_account"},
        {"api_key_id": uuid.UUID("00000000-0000-0000-0000-000000000111")},
        {"delegated_project_authority": True},
    ],
)
def test_valid_proof_cannot_widen_a_confined_caller(model_admission_case, change):
    case = model_admission_case
    caller = case.f.caller.model_copy(update=change)
    assert _actor(case, caller=caller) is None
    if "granted_project_ids" in change:
        caller.granted_project_ids = [case.f.world.f.project]
        assert _actor(case, caller=caller) is None


@pytest.mark.parametrize(
    "boundary",
    ["caller", "project", "conversation", "message", "deleted_message", "receipt", "tamper"],
)
def test_saved_native_ref_is_bound_to_its_exact_root(model_admission_case, boundary):
    case = model_admission_case
    overrides = {}
    if boundary == "caller":
        overrides["caller"] = case.f.case.user
    elif boundary == "project":
        overrides["project_id"] = uuid.uuid4()
    elif boundary == "conversation":
        overrides["conversation_id"] = uuid.uuid4()
    elif boundary == "message":
        overrides["admission"] = (uuid.uuid4(), case.admission[1])
    else:
        with Session(case.f.world.owner_engine) as owner:
            message = owner.get(Message, case.message_id)
            if boundary == "deleted_message":
                owner.delete(message)
                owner.commit()
                assert _actor(case) is None
                return
            metadata = dict(message.metadata_json)
            if boundary == "receipt":
                metadata.pop(NATIVE_MODEL_ADMISSIONS_KEY)
            else:
                entries = dict(metadata[NATIVE_MODEL_ADMISSIONS_KEY])
                saved = dict(entries[str(case.admission[1])])
                saved["project_branch_id"] = str(uuid.uuid4())
                entries[str(case.admission[1])] = saved
                metadata[NATIVE_MODEL_ADMISSIONS_KEY] = entries
            message.metadata_json = metadata
            owner.add(message)
            owner.commit()
    assert _actor(case, **overrides) is None


@pytest.mark.parametrize("scope", ["key_origin", "public_disclosure"])
def test_saved_root_does_not_escape_active_caller_limits(model_admission_case, scope):
    with ExitStack() as stack:
        stack.enter_context(
            api_key_origin_scope([str(uuid.uuid4())])
            if scope == "key_origin"
            else public_disclosure()
        )
        assert _actor(model_admission_case) is None


def test_native_context_is_cleared_for_unadmitted_child_and_restored(model_admission_case):
    case = model_admission_case
    f = case.f
    with native_person(f.requester, caller=f.caller), Session(f.world.owner_engine) as reader:
        assert verified_http_caller() is not None
        assert current_native_model_actor(reader, f.world.f.project) == f.requester
        with agent_model_admission_scope(
            case.factory,
            project_id=f.world.f.project,
            caller=f.caller,
            admission=case.admission,
            conversation_id=case.conversation_id,
        ):
            assert verified_http_caller() is None
            assert current_native_model_actor(reader, f.world.f.project) == f.requester
            assert (
                save_native_model_admission(
                    case.factory,
                    project_id=f.world.f.project,
                    conversation_id=case.conversation_id,
                    message_id=case.message_id,
                    caller=f.caller,
                )
                is None
            )
            with agent_model_admission_scope(
                case.factory,
                project_id=f.world.f.project,
                caller=f.caller,
                admission=None,
                conversation_id=case.conversation_id,
            ):
                assert current_native_model_actor(reader, f.world.f.project) is None
            assert current_native_model_actor(reader, f.world.f.project) == f.requester
        assert verified_http_caller() is not None
        with request_principal_scope():
            assert verified_http_caller() is None
            assert current_native_model_actor(reader, f.world.f.project) is None
        assert current_native_model_actor(reader, f.world.f.project) == f.requester
    assert verified_http_caller() is None


def test_retained_administrator_snapshot_cannot_hide_lost_agent_capability(model_admission_case):
    case = model_admission_case
    f = case.f
    with Session(f.world.owner_engine) as owner:
        person = owner.get(User, f.requester)
        assert not person.is_admin
        person.is_admin = True
        owner.add(person)
        owner.commit()
        retained = f.caller.model_copy(update={"is_admin": person.is_admin})
    assert _actor(case, caller=retained) == f.requester
    with Session(f.world.owner_engine) as owner:
        person = owner.get(User, f.requester)
        person.is_admin = False
        owner.add(person)
        role_id = owner.scalar(
            text("SELECT role_id FROM project_members WHERE project_id=:p AND user_id=:u"),
            {"p": f.world.f.project, "u": f.requester},
        )
        role = owner.get(RoleDefinition, role_id)
        assert {"agent.use", "model.infer", "model.read"} <= set(role.capabilities)
        role.capabilities = [value for value in role.capabilities if value != "agent.use"]
        owner.add(role)
        owner.commit()
    assert _actor(case, caller=retained) is None


def test_non_main_root_is_confined_to_its_admitted_branch(model_admission_case):
    case = model_admission_case
    f = case.f
    with Session(f.world.owner_engine) as owner:
        branch = ProjectBranch(
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            name="Native root boundary",
            created_by=f.requester,
        )
        owner.add(branch)
        owner.flush()
        conversation = owner.get(Conversation, case.conversation_id)
        conversation.project_branch_id = branch.id
        owner.add(conversation)
        owner.commit()
        branch_id = branch.id
    with (
        tenant_scope(f.world.f.tenant),
        selected_branch_scope(branch_id),
        native_person(f.requester, caller=f.caller),
    ):
        admission = save_native_model_admission(
            case.factory,
            project_id=f.world.f.project,
            conversation_id=case.conversation_id,
            message_id=case.message_id,
            caller=f.caller,
        )
        assert _actor(case, admission=admission) == f.requester
    assert _actor(case, admission=admission) is None
    with selected_branch_scope(uuid.uuid4()):
        assert _actor(case, admission=admission) is None


def test_resumed_conversation_retains_its_adopted_key_origin(model_admission_case):
    from backend.core.agent.key_origin import adopt_conversation_api_key_origin
    from backend.core.auth.api_key_origin import current_api_key_origin

    case = model_admission_case
    f = case.f
    key_id = str(uuid.uuid4())
    with Session(f.world.owner_engine) as owner:
        conversation = owner.get(Conversation, case.conversation_id)
        conversation.origin_api_key_ids = [key_id]
        owner.add(conversation)
        owner.commit()
    with native_person(f.requester, caller=f.caller), api_key_origin_scope([]):
        with case.factory() as reader:
            adopt_conversation_api_key_origin(
                reader, conversation_id=case.conversation_id, auth_user=f.caller
            )
        assert current_api_key_origin() == (key_id,)
        assert _actor(case) is None
        assert (
            save_native_model_admission(
                case.factory,
                project_id=f.world.f.project,
                conversation_id=case.conversation_id,
                message_id=case.message_id,
                caller=f.caller,
            )
            is None
        )


def test_nested_real_public_app_read_scope_cannot_keep_outer_native_authority(model_admission_case):
    from backend.api.public_apps.scope import PublicAppRequest
    from backend.modules.public_apps.service import PublicAppScope

    case = model_admission_case
    f = case.f
    request = PublicAppRequest(
        scope=PublicAppScope(
            project_id=f.world.f.project,
            tenant_id=f.world.f.tenant,
            publication_id=uuid.uuid4(),
            display_name="Published fixture",
        ),
        token="test-public-app-scope",
        viewer=SimpleNamespace(user_id=f.requester, guest_id=None, display_name="Native viewer"),
    )
    with native_person(f.requester, caller=f.caller), Session(f.world.owner_engine) as reader:
        assert current_native_model_actor(reader, f.world.f.project) == f.requester
        with request.read_scope():
            assert verified_http_caller() is None
            assert current_native_model_actor(reader, f.world.f.project) is None
            assert _actor(case) is None
        assert current_native_model_actor(reader, f.world.f.project) == f.requester
