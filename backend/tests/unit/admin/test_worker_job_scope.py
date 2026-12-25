"""Reused executions keep the normal broker's tenant and branch boundary."""

import threading
import uuid

import dramatiq
import pytest
from dramatiq.brokers.redis import RedisBroker
from dramatiq.middleware import Retries

from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.core.ops.worker_job import process_job
from backend.tests.support.worker_job_helpers import client as client
from backend.workers import ProjectBranchContextMiddleware, TenantContextMiddleware


@pytest.mark.parametrize(
    "queue",
    [
        "tabular_materialization",
        "asset_graph",
        "connectors",
        "modeling",
        "ontology_extraction",
        "ontology_facets",
        "ontology_summary",
    ],
)
def test_reused_execution_restores_each_delivery_scope(client, queue):
    broker = RedisBroker(
        client=client,
        namespace=uuid.uuid4().hex,
        middleware=[
            Retries(max_retries=0),
            TenantContextMiddleware(),
            ProjectBranchContextMiddleware(),
        ],
    )
    seen = []

    def record_scope():
        seen.append((get_tenant_id(), current_project_branch_id()))

    actor = dramatiq.actor(record_scope, queue_name=queue, broker=broker)
    expected = [(uuid.uuid4(), uuid.uuid4()), (uuid.uuid4(), None), (None, None)]
    for tenant_id, branch_id in expected:
        with tenant_scope(tenant_id), selected_branch_scope(branch_id):
            actor.send()
    assert (
        process_job(
            broker,
            queues=(queue,),
            interrupted=threading.Event(),
            max_deliveries=3,
        )
        == 0
    )
    assert seen == expected
