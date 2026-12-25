"""A governed operation function consumes the same logical graph readers see."""

import uuid

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.function_graph_snapshot import graph_snapshot_input
from backend.tests.integration.network.test_bundled_graph_reads import (
    _graph,
)
from backend.tests.integration.network.test_bundled_graph_reads import (
    _remove_graph_history as _remove_graph_history,
)
from backend.tests.integration.access.test_history_data_access_inheritance import _classify
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("hidden", [False, True])
@pytest.mark.parametrize("selection", [None, {"*": ["missing_field"]}])
def test_function_input_includes_readable_bundles_and_refuses_hidden_bundles(
    engine, owner_engine, access_fixture, hidden, selection
):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        _, nodes, edge = _graph(session, f)
    if hidden:
        _classify(owner_engine, f, nodes[1].id, restricted=True)
    run = OntologyOperationRun(
        project_id=f.project,
        tenant_id=f.tenant,
        operation_type_id=uuid.uuid4(),
        target_entity_id=nodes[0].id,
        proposed_by=uuid.UUID(f.principal.principal_id),
    )
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        target = session.get(Entity, nodes[0].id)
        config = {"max_hops": 2, "entity_property_matches_root": selection}
        if hidden:
            with pytest.raises(OperationValidationError, match="records you can't read"):
                graph_snapshot_input(session, run=run, target=target, config=config)
        elif selection:
            with pytest.raises(OperationValidationError, match="property projections"):
                graph_snapshot_input(session, run=run, target=target, config=config)
        else:
            snapshot, _, _ = graph_snapshot_input(session, run=run, target=target, config=config)
            assert {row["id"] for row in snapshot["entities"]} == {str(node.id) for node in nodes}
            assert [row["id"] for row in snapshot["relationships"]] == [str(edge)]
