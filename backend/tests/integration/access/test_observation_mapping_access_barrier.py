"""A mapping step reads back the records it just wrote in a governed project.

A write a related classification rule reads opens a dependent scan. Until
migration 0888 an open scan hid the project's records behind a refresh barrier;
now every record keeps its committed requirement while the scan runs, so the
step that opened it and every other reader keep reading the project. An
observation mapping that creates an entity must still apply that entity's
lifecycle state in the same step.
"""

import uuid
from datetime import datetime, timezone

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.observations.positional import (
    ObservationMaterializationFailed,
    apply_observation_rows,
)
from backend.modules.permissions.data_access.dependent_scans import drain_dependent_scans
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest
from backend.tests.integration.access.test_access_dependent_scans import _as_reviewer, _scans
from backend.tests.integration.access.test_access_dependent_scans import teams as teams  # noqa: F401
from backend.tests.integration.access.test_access_rules_engine import _run, _visible
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import _mapping
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401

pytestmark = pytest.mark.integration


def _names(session: Session, project: uuid.UUID) -> set[str]:
    return set(
        session.execute(
            text("SELECT canonical_name FROM entities WHERE project_id = :p"), {"p": project}
        ).scalars()
    )


def _as_principal(engine, f):
    return tenant_scope(f.tenant), principal_scope(f.principal), Session(engine)


def test_an_open_scan_hides_the_project_from_no_one(engine, owner_engine, teams):
    f = teams["f"]
    tenant, principal, session = _as_principal(engine, f)
    with tenant, principal, session:
        before = _names(session, f.project)
        with _as_reviewer(session, f, "entity", teams["team"]):
            session.execute(
                text(
                    "UPDATE entities SET properties = jsonb_build_object('team', 'second') "
                    "WHERE id = :id"
                ),
                {"id": teams["team"]},
            )
        assert _names(session, f.project) == before, "a write never hides its own project"
        session.commit()
    assert _scans(owner_engine, teams["rule"]) == 1
    assert "Note" in _visible(engine, f), "another reader keeps reading during the scan"

    tenant, principal, session = _as_principal(engine, f)
    with tenant, principal, session:
        with _as_reviewer(session, f, "entity", teams["two"]):
            session.execute(
                text(
                    "UPDATE entities SET properties = jsonb_build_object('nickname', 'Two') "
                    "WHERE id = :id"
                ),
                {"id": teams["two"]},
            )
        assert "Note" in _names(session, f.project), "another write's scan hides nothing"
        session.rollback()

    drain_dependent_scans(lambda: Session(owner_engine))
    assert "Note" in _visible(engine, f)


@pytest.fixture
def ingesting_tenant(owner_engine, teams):
    """An active tenant row, which storage writes need to pass metering admission.

    Ingest records lineage edges the access fixture does not know about; they
    go before it deletes the user who created them. Usage admissions keep the
    tenant row referenced, so teardown retires it the way the product does.
    """
    f = teams["f"]
    yield teams
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM asset_edges WHERE created_by = :u"),
            {"u": f.principal.principal_id},
        )
        connection.execute(
            text("UPDATE tenants SET status = 'deleted', deleted_at = now() WHERE id = :t"),
            {"t": f.tenant},
        )


def _athlete_type(owner_engine, f) -> None:
    with Session(owner_engine) as session:
        session.add(
            EntityTypeDefinition(
                tenant_id=f.tenant,
                project_id=f.project,
                name="athlete",
                display_name="Athlete",
                properties=[],
                operational_config={
                    "enabled": True,
                    "initial_state": "active",
                    "states": [{"name": "active"}, {"name": "departed"}],
                },
            )
        )
        session.commit()


_OBSERVED = datetime(2026, 11, 8, tzinfo=timezone.utc).isoformat()
_ROWS = [
    {"athlete_key": "Athlete Three", "lifecycle": "active", "observed_at": _OBSERVED},
    {"athlete_key": "Athlete Four", "lifecycle": "departed", "observed_at": _OBSERVED},
]


def _state_mapping(session, table, property_mappings):
    mapping = _mapping(
        session,
        table,
        entity_type="athlete",
        identity_columns=["athlete_key"],
        name_column="athlete_key",
        property_mappings=property_mappings,
    )
    mapping.mapping_config = {
        **mapping.mapping_config,
        "observation_bindings": {
            "state": {
                "value_column": "lifecycle",
                "observed_at_column": "observed_at",
                "value_to_state": {"active": "active", "departed": "departed"},
            }
        },
    }
    session.add(mapping)
    session.commit()
    return mapping


def _apply(session, project, table, mapping, f):
    return apply_observation_rows(
        session,
        project=project,
        datatable=table,
        mapping=mapping,
        frame=pd.DataFrame(_ROWS),
        materialization_source="test:athletes",
        projection_trigger_kind="pipeline_apply_mapping",
        actor_id=uuid.UUID(f.principal.principal_id),
        relationships=False,
    )


def test_mapping_step_applies_state_to_the_entities_it_creates(
    engine, owner_engine, ingesting_tenant
):
    f = ingesting_tenant["f"]
    _athlete_type(owner_engine, f)
    tenant, principal, session = _as_principal(engine, f)
    with tenant, principal, session:
        project = session.get(Project, f.project)
        table = ingest(session, project, pd.DataFrame(_ROWS), "athletes")
        mapping = _state_mapping(
            session,
            table,
            [{"column": "lifecycle", "property": "lifecycle", "type": "string"}],
        )
        result = _apply(session, project, table, mapping, f)
        assert result.state_observation_count == 2
        assert {"Athlete Three", "Athlete Four", "Note"} <= _names(session, f.project)
        session.commit()
    drain_dependent_scans(lambda: Session(owner_engine))
    _run(owner_engine)


def test_a_failed_ontology_build_fails_the_step_with_its_own_reason(
    engine, owner_engine, ingesting_tenant
):
    """A build that fails must not surface as entities that were never created."""
    f = ingesting_tenant["f"]
    _athlete_type(owner_engine, f)
    tenant, principal, session = _as_principal(engine, f)
    with tenant, principal, session:
        project = session.get(Project, f.project)
        table = ingest(session, project, pd.DataFrame(_ROWS), "athletes")
        mapping = _state_mapping(session, table, [])
        with pytest.raises(ObservationMaterializationFailed, match="records no facts"):
            _apply(session, project, table, mapping, f)
        session.rollback()
