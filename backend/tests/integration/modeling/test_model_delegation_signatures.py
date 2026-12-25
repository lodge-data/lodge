"""Caller-written legacy metadata cannot become durable model authority."""

import copy
import uuid

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.config import settings
from backend.core.auth.api_key_origin import api_key_origin_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.ontology.identity_resolution.contract_admin import supersede_contract
from backend.modules.ontology.identity_resolution.model_delegation import (
    CONTRACT_MODEL_DELEGATION_KEY,
    read_contract_model_delegation,
    validate_model_delegation,
)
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
from backend.tests.support.entity_encoder_access import native_person, system_actor

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


def _validate(f, receipt, **overrides):
    return validate_model_delegation(
        receipt,
        **{
            "project_id": f.world.f.project,
            "tenant_id": f.world.f.tenant,
            "project_branch_id": None,
            "blocking_config": f.config,
            "contract_id": f.contract.id,
            "contract_version": f.contract.version,
            **overrides,
        },
    )


def test_receipt_covers_full_identity_row_and_scope_and_rejects_legacy(encoder_access):
    f = encoder_access
    assert _validate(f, f.authority) == f.authority
    for key in f.authority:
        altered = copy.deepcopy(f.authority)
        altered[key] = "caller-crafted replacement"
        assert _validate(f, altered) is None, key
    for key in f.authority["pins"][0]:
        altered = copy.deepcopy(f.authority)
        altered["pins"][0][key] = "caller-crafted replacement"
        assert _validate(f, altered) is None, key
    unsigned = {key: value for key, value in f.authority.items() if key != "signature"}
    assert _validate(f, unsigned) is None
    assert _validate(f, f.authority, contract_id=uuid.uuid4()) is None
    assert _validate(f, f.authority, contract_version=f.contract.version + 1) is None
    assert _validate(f, f.authority, project_id=uuid.uuid4()) is None
    assert _validate(f, f.authority, tenant_id=uuid.uuid4()) is None
    assert _validate(f, f.authority, project_branch_id=uuid.uuid4()) == f.authority


def test_signing_key_rotation_requires_fresh_native_authorization(encoder_access, monkeypatch):
    f = encoder_access
    monkeypatch.setattr(settings, "auth_signing_key", "rotated-test-key-" + uuid.uuid4().hex)
    assert _validate(f, f.authority) is None
    assert read_contract_model_delegation(f.contract) is None


@pytest.mark.parametrize("machine_origin", [False, True])
def test_only_reviewed_unchanged_system_successor_can_reseal_native_policy(
    encoder_access, monkeypatch, machine_origin
):
    f = encoder_access
    origin = [str(uuid.uuid4())] if machine_origin else []
    with (
        system_actor(monkeypatch, f.world, "run_tabular_materialization_actor"),
        api_key_origin_scope(origin),
        Session(f.world.owner_engine) as owner,
    ):
        current = owner.get(type(f.contract), f.contract.id)
        successor = supersede_contract(
            owner,
            tenant_id=f.world.f.tenant,
            project_id=f.world.f.project,
            entity_type_name=current.entity_type_name,
            current=current,
            preserve_model_delegation=True,
        )
        receipt = read_contract_model_delegation(successor)
        assert receipt is not None
        assert receipt["contract_id"] == str(successor.id)
        assert receipt["previous_contract_id"] == str(current.id)
        assert receipt["previous_contract_version"] == current.version
        assert receipt["pins"] == f.authority["pins"]
        assert _validate(f, receipt) is None
        owner.rollback()


def test_caller_metadata_and_private_preserve_flag_do_not_authorize_a_new_pin(encoder_access):
    f = encoder_access
    for native, key in ((False, False), (False, True), (True, True)):
        with Session(f.world.owner_engine) as owner:
            current = owner.get(type(f.contract), f.contract.id)
            with api_key_origin_scope([str(uuid.uuid4())] if key else []):
                context = (
                    native_person(f.requester, caller=f.caller)
                    if native
                    else selected_branch_scope(None)
                )
                with context, pytest.raises(HTTPException) as denied:
                    supersede_contract(
                        owner,
                        tenant_id=f.world.f.tenant,
                        project_id=f.world.f.project,
                        entity_type_name=current.entity_type_name,
                        current=current,
                        preserve_model_delegation=True,
                        metadata_json={CONTRACT_MODEL_DELEGATION_KEY: f.authority},
                    )
                assert denied.value.status_code == 403
            owner.rollback()
