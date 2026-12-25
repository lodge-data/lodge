"""Real PostgreSQL target lookup and DuckDB joins across numeric Arrow types."""

import json
import uuid
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import pyarrow as pa
import pytest
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import (
    native_relationship_dimensions,
    targets,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.relationship_targets import (
    row_relationship_targets,
    self_reference_target_row_keys,
)
from backend.modules.ontology.tabular_mapping.materialization.row_prefetch import (
    prefetch_direct_target_windows,
    release_direct_target_windows,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping
from backend.tests.unit.ontology.test_native_aggregate_relationships import _DuckStore


@pytest.mark.parametrize("windowed", [False, True])
@pytest.mark.parametrize(
    "target_type,source_type",
    [
        ("BIGINT", pa.float64()),
        ("BIGINT", pa.int64()),
        ("DOUBLE", pa.float64()),
        ("BIGINT", pa.decimal128(12, 2)),
    ],
)
def test_numeric_foreign_keys_resolve_declared_targets_in_all_lookup_paths(
    db_session: Session,
    project: Project,
    monkeypatch,
    windowed: bool,
    target_type: str,
    source_type,
) -> None:
    table, mapping = source_mapping(
        db_session, project, entity_type="team", identity_columns=["teamid"]
    )
    table.columns = [{"name": "teamid", "type": target_type}]
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="test",
        status="completed",
    )
    db_session.add(run)
    db_session.flush()
    endpoints = {}
    for raw_identity in (101, 202):
        identity = float(raw_identity) if target_type == "DOUBLE" else raw_identity
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="team",
            canonical_name=str(identity),
        )
        db_session.add(entity)
        db_session.flush()
        db_session.add(
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                entity_id=entity.id,
                row_key=_row_key(table.id, {"teamid": identity}),
                identity_values={"teamid": identity},
            )
        )
        endpoints[identity] = entity.id
    db_session.flush()
    if windowed:
        monkeypatch.setattr(targets, "DIRECT_TARGET_PRELOAD_BYTE_BUDGET", 0)
    source = [
        {"homeid": 101.0, "awayid": 202.0},
        {"homeid": 202.0, "awayid": 101.0},
        {"homeid": None, "awayid": 202.5 if pa.types.is_floating(source_type) else 9999},
    ]
    if pa.types.is_decimal(source_type):
        source = [
            {key: None if value is None else Decimal(str(value)) for key, value in row.items()}
            for row in source
        ]
    relationships = [
        {
            "source_columns": [column],
            "target_identity_columns": ["teamid"],
            "target_mapping_id": str(mapping.id),
            "relationship_type": "involves",
            "unresolved_target_policy": "skip",
        }
        for column in ("homeid", "awayid")
    ]
    validation = MappingValidation(
        entity_type="game",
        identity_columns=["gameid"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=relationships,
    )
    rows = RowSource.from_list(source)
    resolved = targets._prepare_relationship_target_resolvers(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        validation=validation,
        rows=rows,
    )
    windows = prefetch_direct_target_windows(source, resolved_relationship_mappings=resolved)
    try:
        for index, row in enumerate(source):
            for relationship in resolved:
                identity, endpoint = list(
                    row_relationship_targets(relationship, row=row, row_index=index)
                )[0]
                raw = row[relationship.relationship["source_columns"][0]]
                assert (endpoint.id if endpoint else None) == endpoints.get(raw)
                if endpoint:
                    assert type(identity["teamid"]) is (float if target_type == "DOUBLE" else int)
    finally:
        release_direct_target_windows(windows)
    for relationship in resolved:
        fallback = replace(
            relationship,
            direct_target_entities_by_identity=None,
            target_entities_by_row_key={
                _row_key(table.id, {"teamid": value}): db_session.get(Entity, entity_id)
                for value, entity_id in endpoints.items()
            },
        )
        for index, row in enumerate(source):
            _, endpoint = list(row_relationship_targets(fallback, row=row, row_index=index))[0]
            assert (endpoint.id if endpoint else None) == endpoints.get(
                row[relationship.relationship["source_columns"][0]]
            )
        assert self_reference_target_row_keys(
            source[:2], mapping_id=mapping.id, resolved_relationship_mappings=[fallback]
        ) == {_row_key(table.id, {"teamid": value}) for value in endpoints}
    from backend.modules.ontology.tabular_mapping.materialization.target_hydration import (
        _resolve_postgres_identity_batch,
    )

    hydrated = []
    _resolve_postgres_identity_batch(
        db_session,
        cursor=SimpleNamespace(add_target_entities=hydrated.extend),
        mapping=mapping,
        identity_batch=[
            (str(i), json.dumps({"teamid": row["homeid"]}, default=str))
            for i, row in enumerate(source)
        ],
        tenant_id=project.tenant_id,
        project_id=project.id,
        cancellation_probe=None,
        source_column_types={"teamid": "DECIMAL(12,2)"} if pa.types.is_decimal(source_type) else {},
    )
    assert {key: endpoint.id for key, endpoint in hydrated} == {
        "0": endpoints[101],
        "1": endpoints[202],
    }
    store = _DuckStore()
    store.column_arrow_type = lambda _column: source_type
    source_arrow = pa.Table.from_pylist(
        source, schema=pa.schema([("homeid", source_type), ("awayid", source_type)])
    )
    store.connection.register("input_rows", source_arrow)
    store.execute("CREATE TABLE lodge_source AS SELECT * FROM input_rows")
    envelope = SimpleNamespace(tenant_id=project.tenant_id, project_id=project.id)
    try:
        for ordinal, relationship in enumerate(resolved):
            native_relationship_dimensions.create_targets(
                store,
                ordinal=ordinal,
                resolved=relationship,
                result=SimpleNamespace(scratch=SimpleNamespace(session=db_session)),
                projection_envelope=envelope,
                source_rows=rows,
            )
            column = relationship.relationship["source_columns"][0]
            found = store.execute(
                f'SELECT source."{column}", target.target_entity_id FROM lodge_source source '
                f'JOIN lodge_targets_{ordinal} target ON source."{column}" = target."{column}" '
                "ORDER BY 1"
            ).fetchall()
            assert found == [
                (float(identity), str(endpoints[identity])) for identity in sorted(endpoints)
            ]
    finally:
        store.connection.close()


def test_untyped_entity_row_hash_is_not_changed():
    table = uuid.uuid4()
    assert _row_key(table, {"id": 123}) != _row_key(table, {"id": 123.0})
