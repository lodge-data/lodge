"""Unknown values stay stable evidence; missing or hidden fields never do."""

import uuid

import pandas as pd
import pytest
from sqlmodel import col, select

from backend.models.knowledge.entities import Entity
from backend.modules.managed_pipelines.identity_guard import (
    guard_identity_snapshot,
    guard_identity_table,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest
from backend.tests.integration.ontology.test_pipeline_identity_guard import GUARD, seed
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import _mapping
from backend.tests.support.branch_worker import branch_worker_scope

pytestmark = pytest.mark.integration


def nullable_snapshot(db_session, project):
    _, _, rows = seed(db_session, project)
    rows[0]["clock"] = None
    entity = db_session.exec(
        select(Entity).where(
            col(Entity.project_id) == project.id, col(Entity.canonical_name) == "a"
        )
    ).one()
    entity.properties = {**entity.properties, "clock": None, "review": "preserve"}
    db_session.add(entity)
    table = ingest(db_session, project, pd.DataFrame(rows), "nullable_plays")
    mapping = _mapping(
        db_session,
        table,
        entity_type="play",
        identity_columns=["record_id"],
        name_column="record_id",
        property_mappings=[
            {"column": f, "property": f, "type": "string"}
            for f in ("group_id", "record_id", "clock", "team")
        ],
    )
    db_session.commit()
    return table, mapping, rows, entity


def test_same_explicit_null_survives_actual_table_read(db_session, project):
    table, mapping, _, entity = nullable_snapshot(db_session, project)
    with branch_worker_scope(db_session):
        guard_identity_table(
            db_session,
            project=project,
            mapping=mapping,
            table=table,
            config=GUARD,
            transaction_id=table.live_transaction_id,
        )
    assert db_session.get(Entity, entity.id).properties["review"] == "preserve"


@pytest.mark.parametrize(
    "change", ["incoming_missing", "stored_missing", "new_value", "nan", "infinity"]
)
def test_unknown_does_not_match_missing_changed_or_nonfinite(db_session, project, change):
    _, mapping, rows, entity = nullable_snapshot(db_session, project)
    if change == "incoming_missing":
        del rows[0]["clock"]
    elif change == "stored_missing":
        entity.properties = {k: v for k, v in entity.properties.items() if k != "clock"}
        db_session.add(entity)
        db_session.commit()
    else:
        rows[0]["clock"] = {"new_value": "09:00", "nan": float("nan"), "infinity": float("inf")}[
            change
        ]
    with (
        branch_worker_scope(db_session),
        pytest.raises(ManagedPipelineValidationError, match="evidence changed"),
    ):
        guard_identity_snapshot(
            db_session, project=project, mapping=mapping, rows=rows, config=GUARD
        )


def test_hidden_null_property_is_not_a_readable_null(db_session, project):
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.assets import AssetKind
    from backend.modules.permissions.data_access.property_values import set_rule_properties
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
    from backend.tests.support.guest_access import define_dimension, owner_role

    _, mapping, rows, entity = nullable_snapshot(db_session, project)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        defined = define_dimension(db_session, project, "nullable-evidence", ["restricted"])
        floor = AccessRequirements(
            frozenset(
                {ScopeRequirement(defined.dimension, frozenset({defined.keys["restricted"]}))}
            )
        )
        with owner_role(db_session):
            set_rule_properties(
                db_session, project.id, AssetKind.ENTITY, entity.id, uuid.uuid4(), {"clock": floor}
            )
        db_session.commit()
        with pytest.raises(ManagedPipelineValidationError, match="evidence changed"):
            guard_identity_snapshot(
                db_session, project=project, mapping=mapping, rows=rows, config=GUARD
            )
