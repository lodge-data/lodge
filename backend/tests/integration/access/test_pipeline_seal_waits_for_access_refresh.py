"""A step's seal waits while a table it reads is held, instead of failing.

A table that was just written is held from other transactions until the access
worker classifies it. A pipeline step that cannot read it to seal its outputs
must hold rather than report its input as unavailable. A classification rule
that is still applying hides nothing (migration 0888), so it never makes the
seal wait.
"""

import uuid

import pytest
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineAccessRefreshing,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.runtime.snapshot_capture import table_evidence
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.tests.integration.access.test_access_rules_engine import _actor, _run
from backend.tests.integration.tabular.test_governed_table_reader import access_fixture as access_fixture
from backend.tests.integration.tabular.test_governed_table_reader import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.tabular.test_governed_table_reader import world as world
from backend.tests.support.data_access import hold_table

pytestmark = pytest.mark.integration


def _evidence(w, table_id: uuid.UUID):
    with w.as_viewer() as viewer:
        project = viewer.session.get(Project, w.f.project)
        return table_evidence(
            viewer.session,
            project,
            uuid.UUID(w.f.principal.principal_id),
            [{"asset_kind": "datatable", "asset_id": str(table_id)}],
        )


def _unapplied_athlete_rule(w) -> None:
    with Session(w.owner_engine) as session:
        create_rule(
            session,
            w.f.project,
            _actor(w.f),
            name="Athletes follow their team",
            rule=ClassificationRule.model_validate(
                {
                    "selector": {"asset_kinds": ["entity"], "entity_types": ["athlete"]},
                    "scopes": [
                        {
                            "dimension_id": w.f.dimension,
                            "values": {"source": "field", "path": ["properties", "team"]},
                        }
                    ],
                }
            ),
        )
        session.commit()


def test_seal_reads_through_an_unapplied_rule_and_waits_for_a_held_table(world) -> None:
    world.grant(world.f.first, world.f.second)
    reads, _ = _evidence(world, world.table_id)
    assert reads

    _unapplied_athlete_rule(world)
    assert _evidence(world, world.table_id)[0] == reads, "an applying rule hides nothing"

    hold_table(world.owner_engine, world.f.project, world.table_id, held=True)
    with pytest.raises(ManagedPipelineAccessRefreshing):
        _evidence(world, world.table_id)

    hold_table(world.owner_engine, world.f.project, world.table_id, held=False)
    _run(world.owner_engine)
    assert _evidence(world, world.table_id)[0] == reads


def test_a_table_that_does_not_exist_is_still_unavailable(world) -> None:
    world.grant(world.f.first, world.f.second)
    with pytest.raises(ManagedPipelineValidationError, match="table input is unavailable"):
        _evidence(world, uuid.uuid4())
