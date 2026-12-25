"""A valid successor cycle pass adopts original M2 checkpoint input custody."""

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.modules.object_storage import get_object_storage
from backend.modules.ontology.identity_resolution.durable_checkpoints import (
    ResolutionCheckpointStore,
)
from backend.modules.ontology.identity_resolution.model_result_access import (
    require_resolution_run_model_reads,
)
from backend.modules.ontology.identity_resolution.runs.runs import run_contract_resolution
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
from backend.tests.integration.modeling.test_entity_encoder_consumed_context import _setup
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access
from backend.tests.support.entity_encoder_access import native_person, system_actor
from backend.tests.support.entity_encoder_input_runs import ordinary_m2_run

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


def _adopt_pass(f, monkeypatch, root_id):
    def factory():
        return Session(f.world.owner_engine)

    store = ResolutionCheckpointStore(
        tenant_id=f.world.f.tenant,
        project_id=f.world.f.project,
        run_id=root_id,
        session_factory=factory,
        storage=get_object_storage(),
    )
    with system_actor(monkeypatch, f.world), Session(f.world.owner_engine) as owner:
        child = run_contract_resolution(
            owner,
            tenant_id=f.world.f.tenant,
            project_id=f.world.f.project,
            contract_id=f.contract.id,
            actor_id=f.requester,
            apply_auto_merge=False,
            compile_graph_revision=False,
            include_sql_blocking=False,
            checkpoint_store=store,
            durable_session_factory=factory,
            cycle_run_id=root_id,
        ).run
        owner.commit()
        child_id = child.id
        assert child_id != root_id and child.status == "completed"
    return child_id


def test_real_m2_successor_pass_adopts_exact_original_inputs_from_the_same_root(
    encoder_access, monkeypatch
):
    f = encoder_access
    _setup(f, monkeypatch)
    root_id, _ = ordinary_m2_run(f, monkeypatch)

    child_id = _adopt_pass(f, monkeypatch, root_id)
    with native_person(f.requester, caller=f.caller), Session(f.world.engine) as reader:
        require_resolution_run_model_reads(
            reader, [reader.get(EntityResolutionRun, child_id)], user=f.caller
        )
        require_resolution_run_model_reads(
            reader, [reader.get(EntityResolutionRun, root_id)], user=f.caller
        )

    f.grant(f.world.f.first, f.world.f.second)
    with native_person(f.requester, caller=f.caller), Session(f.world.engine) as reader:
        for run_id in (root_id, child_id):
            with pytest.raises(HTTPException) as denied:
                require_resolution_run_model_reads(
                    reader, [reader.get(EntityResolutionRun, run_id)], user=f.caller
                )
            assert denied.value.status_code == 403
