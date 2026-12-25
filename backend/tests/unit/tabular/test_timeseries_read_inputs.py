"""Prepared time-series inputs cannot cross their explicit read scope."""

import uuid
from types import SimpleNamespace

import pytest

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.ontology.timeseries.read_inputs import TimeSeriesReadInputs


@pytest.mark.parametrize(
    "changed", ["session", "entity", "project", "tenant", "branch", "properties"]
)
def test_prepared_inputs_reject_other_scope(changed):
    session = object()
    entity = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    tenant, branch = uuid.uuid4(), uuid.uuid4()
    properties = frozenset({"value"})
    inputs = TimeSeriesReadInputs(
        session, frozenset({(entity.id, entity.project_id)}), tenant, branch, properties, {}, {}
    )
    with selected_branch_scope(branch):
        inputs.validate(session, [entity], tenant, properties)
    if changed == "session":
        session = object()
    elif changed == "entity":
        entity = SimpleNamespace(id=uuid.uuid4(), project_id=entity.project_id)
    elif changed == "project":
        entity = SimpleNamespace(id=entity.id, project_id=uuid.uuid4())
    elif changed == "tenant":
        tenant = uuid.uuid4()
    elif changed == "branch":
        branch = uuid.uuid4()
    else:
        properties = frozenset({"other"})
    with selected_branch_scope(branch), pytest.raises(ValueError, match="outside their read scope"):
        inputs.validate(session, [entity], tenant, properties)
