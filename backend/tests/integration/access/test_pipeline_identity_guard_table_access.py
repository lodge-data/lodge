"""The identity guard reads a table only when the reader can see all of it."""

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.modules.managed_pipelines import identity_guard
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import _seed_ontology
from backend.tests.integration.tabular.test_governed_table_reader import access_fixture as access_fixture
from backend.tests.integration.tabular.test_governed_table_reader import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.tabular.test_governed_table_reader import world as world

pytestmark = pytest.mark.integration


def test_identity_guard_rejects_hidden_rows_before_comparing(world, monkeypatch):
    checked = []
    monkeypatch.setattr(
        identity_guard, "guard_identity_snapshot", lambda *a, **kw: checked.append(kw)
    )
    w = world
    w.grant(w.f.first)
    with w.as_viewer() as viewer:
        with pytest.raises(ManagedPipelineValidationError, match="complete table"):
            identity_guard.guard_identity_table(
                viewer.session,
                project=SimpleNamespace(id=w.f.project),
                mapping=SimpleNamespace(),
                table=viewer.table,
                config={},
                transaction_id=viewer.table.live_transaction_id,
            )
        assert not checked
    w.grant(w.f.first, w.f.second)
    with w.as_viewer() as viewer:
        identity_guard.guard_identity_table(
            viewer.session,
            project=SimpleNamespace(id=w.f.project),
            mapping=SimpleNamespace(),
            table=viewer.table,
            config={},
            transaction_id=viewer.table.live_transaction_id,
        )
    assert len(checked) == 1
    assert len(checked[0]["rows"]) == 10


def test_unused_private_tuple_does_not_block_complete_table(world, monkeypatch):
    w = world
    w.grant(w.f.first, w.f.second)
    with Session(w.owner_engine) as session:
        intern_requirements(
            session, w.f.project, AccessRequirements(markings=frozenset({w.f.marking}))
        )
        session.commit()
    checked = []
    monkeypatch.setattr(
        identity_guard, "guard_identity_snapshot", lambda *a, **kw: checked.append(kw)
    )
    with w.as_viewer() as viewer:
        assert not viewer.session.scalar(
            text("SELECT lodge_project_copy_complete(:p)"), {"p": w.f.project}
        )
        identity_guard.guard_identity_table(
            viewer.session,
            project=SimpleNamespace(id=w.f.project),
            mapping=SimpleNamespace(),
            table=viewer.table,
            config={},
            transaction_id=viewer.table.live_transaction_id,
        )
    assert len(checked[0]["rows"]) == 10


def test_hidden_existing_entity_blocks_identity_comparison(world):
    w = world
    props = {"group_id": "batch", "record_id": "a", "clock": "10:00"}
    config = {
        "group_column": "group_id",
        "identity_column": "record_id",
        "compare_columns": ["clock"],
    }
    mapping = SimpleNamespace(
        mapping_config={
            "entity_type": "play",
            "identity_columns": ["record_id"],
            "property_mappings": [{"column": k, "property": k, "type": "string"} for k in props],
        }
    )
    with Session(w.owner_engine) as session:
        _seed_ontology(session, tenant_id=w.f.tenant, project_id=w.f.project, entity_types=["play"])
        entity = Entity(
            tenant_id=w.f.tenant,
            project_id=w.f.project,
            entity_type="play",
            canonical_name="a",
            properties=props,
        )
        session.add(entity)
        session.flush()
        session.execute(
            text("UPDATE entities SET own_access_tuple_id=:t WHERE id=:id"),
            {"t": w.second, "id": entity.id},
        )
        entity_id = entity.id
        session.commit()
    w.grant(w.f.first)
    with w.as_viewer() as viewer:
        with pytest.raises(ManagedPipelineValidationError, match="every existing record"):
            identity_guard.guard_identity_snapshot(
                viewer.session,
                project=SimpleNamespace(id=w.f.project),
                mapping=mapping,
                rows=[props],
                config=config,
            )
        unrelated = SimpleNamespace(
            mapping_config={**mapping.mapping_config, "entity_type": "other"}
        )
        identity_guard.guard_identity_snapshot(
            viewer.session,
            project=SimpleNamespace(id=w.f.project),
            mapping=unrelated,
            rows=[props],
            config=config,
        )
        assert not viewer.session.scalar(
            text(
                "SELECT lodge_identity_population_complete(:p, 'play', CAST(:ids AS uuid[]), NULL)"
            ),
            {"p": uuid.uuid4(), "ids": [entity_id]},
        )
    w.grant(w.f.first, w.f.second)
    with w.as_viewer() as viewer:
        identity_guard.guard_identity_snapshot(
            viewer.session,
            project=SimpleNamespace(id=w.f.project),
            mapping=mapping,
            rows=[props],
            config=config,
        )
        assert not viewer.session.scalar(
            text(
                "SELECT lodge_identity_population_complete(:p, 'play', CAST(:ids AS uuid[]), NULL)"
            ),
            {"p": w.f.project, "ids": [None, uuid.uuid4()]},
        )
    with Session(w.owner_engine) as session:
        branch = ProjectBranch(project_id=w.f.project, tenant_id=w.f.tenant, name="private branch")
        session.add(branch)
        session.flush()
        branch_id = branch.id
        session.execute(
            text("UPDATE entities SET project_branch_id=:b WHERE id=:id"),
            {"b": branch_id, "id": entity_id},
        )
        session.commit()
    w.grant(w.f.first)
    with w.as_viewer() as viewer:
        identity_guard.guard_identity_snapshot(
            viewer.session,
            project=SimpleNamespace(id=w.f.project),
            mapping=mapping,
            rows=[props],
            config=config,
        )
    with selected_branch_scope(branch_id), w.as_viewer() as viewer:
        with pytest.raises(ManagedPipelineValidationError, match="every existing record"):
            identity_guard.guard_identity_snapshot(
                viewer.session,
                project=SimpleNamespace(id=w.f.project),
                mapping=mapping,
                rows=[props],
                config=config,
            )
