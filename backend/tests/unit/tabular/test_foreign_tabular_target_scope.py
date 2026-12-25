"""Foreign tabular targets must belong to a real shared tenant."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.foreign_targets import ensure_target_project_in_tenant


def test_tenantless_projects_cannot_be_foreign_targets():
    source_id, target_id = uuid4(), uuid4()
    projects = {
        source_id: SimpleNamespace(tenant_id=None),
        target_id: SimpleNamespace(tenant_id=None),
    }
    session = SimpleNamespace(get=lambda _model, project_id: projects.get(project_id))

    with pytest.raises(MappingValidationError, match="organization"):
        ensure_target_project_in_tenant(
            session, source_project_id=source_id, target_project_id=target_id, label="target"
        )
