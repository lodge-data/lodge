"""Seed a LOCAL Lodge database with the synthetic ontology a scenario describes.

    ./scripts/dev-local-env.sh -- uv run ... python -m scripts.loadtest.seed \\
        --scenario scripts/loadtest/scenarios/sports_analytics_360.yaml

Writes entities, their static properties, and DataTable-backed time-series
through the same models and cache builders production uses, so the cohort,
history and snapshot reads exercise the real storage paths. Refuses to run
against a non-local database: it creates thousands of rows.
"""

from __future__ import annotations

import argparse
import random
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pyarrow as pa
import yaml
from sqlmodel import Session, select

from .seed_values import SeedError, link_index, series_value, static_value


def local_only(url: str) -> None:
    host = urlparse(url).hostname
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise SeedError(f"refusing to seed non-local database host {host!r}")


def _period_timestamps(period: dict[str, Any]) -> list[datetime]:
    start = datetime.fromisoformat(period["start"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(period["end"].replace("Z", "+00:00"))
    rows = int(period["rows"])
    step = (end - start) / (rows + 1)
    return [(start + step * (n + 1)).astimezone(timezone.utc) for n in range(rows)]


def _value_type_of(value: Any) -> str:
    return "number" if isinstance(value, (int, float)) and not isinstance(value, bool) else "string"


def _statics(spec: dict[str, Any], scale: float) -> list[dict[str, Any]]:
    count = max(1, int(spec["count"] * scale))
    return [
        {name: static_value(value, index, count) for name, value in spec["static"].items()}
        for index in range(count)
    ]


def _arrow_table(
    spec: dict[str, Any],
    rows: list[dict[str, Any]],
) -> pa.Table:
    series = spec["series"]
    columns: dict[str, list[Any]] = {
        series["identity_property"]: [],
        series["timestamp_column"]: [],
    }
    for prop in series["properties"]:
        columns[prop["name"]] = []
    for row in rows:
        for name, value in row.items():
            columns[name].append(value)
    return pa.table(columns)


def _series_rows(
    spec: dict[str, Any],
    statics: list[dict[str, Any]],
    all_statics: dict[str, list[dict[str, Any]]],
    rng: random.Random,
) -> list[dict[str, Any]]:
    series = spec["series"]
    rows: list[dict[str, Any]] = []
    for index, entity in enumerate(statics):
        for period in series["periods"]:
            for stamp in _period_timestamps(period):
                row: dict[str, Any] = {
                    series["identity_property"]: entity[series["identity_property"]],
                    series["timestamp_column"]: stamp.replace(tzinfo=None),
                }
                for prop in series["properties"]:
                    linked = None
                    link = prop["value"].get("link")
                    if link:
                        target = all_statics[link["entity_type"]]
                        linked = target[link_index(prop["value"], index, len(target))]
                    value = series_value(
                        prop["value"],
                        statics=entity,
                        period=period,
                        index=index,
                        rng=rng,
                        linked=linked,
                    )
                    row[prop["name"]] = str(value) if prop["type"] == "string" else float(value)
                rows.append(row)
    return rows


def seed(session: Session, scenario_seed: dict[str, Any], scale: float, rng_seed: int) -> None:
    import backend.main  # noqa: F401  registers every SQLModel table the ORM relationships name
    from backend.models.knowledge.entities import Entity
    from backend.models.knowledge.ontology_property_definitions import (
        OntologyPropertyDefinition,
    )
    from backend.models.projects.projects import Project

    project = session.exec(select(Project).where(Project.name == scenario_seed["project"])).first()
    if project is None:
        raise SeedError(f"project {scenario_seed['project']!r} does not exist; run make seed-local")
    rng = random.Random(rng_seed)
    specs = scenario_seed["entity_types"]
    all_statics = {spec["type"]: _statics(spec, scale) for spec in specs}

    _clear(session, project, specs, Entity)
    _register_definitions(session, project, specs, all_statics, OntologyPropertyDefinition)
    for spec in specs:
        entities = _create_entities(session, project, spec, all_statics[spec["type"]], Entity)
        if "series" in spec:
            rows = _series_rows(spec, all_statics[spec["type"]], all_statics, rng)
            _publish_series(session, project, spec, entities, rows)
        print(f"seeded {len(entities)} {spec['type']} entities", flush=True)


def _clear(session, project, specs, entity_model) -> None:
    """Remove what an earlier run of this seed created."""
    from sqlalchemy import delete

    from backend.models.tables.data_tables import DataTable

    names = [spec["series"]["mapping_name"] for spec in specs if "series" in spec]
    session.exec(
        delete(DataTable).where(
            DataTable.project_id == project.id, DataTable.display_name.in_(names)
        )
    )
    session.exec(
        delete(entity_model).where(
            entity_model.project_id == project.id,
            entity_model.entity_type.in_([spec["type"] for spec in specs]),
        )
    )
    session.commit()


def _register_definitions(session, project, specs, all_statics, model) -> None:
    existing = set(session.exec(select(model.name).where(model.project_id == project.id)).all())
    for spec in specs:
        sample = all_statics[spec["type"]][0]
        for name, value in sample.items():
            if name in existing:
                continue
            existing.add(name)
            session.add(
                model(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    name=name,
                    value_type=_value_type_of(value),
                )
            )
    session.commit()


def _create_entities(session, project, spec, statics, entity_model) -> list[Any]:
    from backend.modules.ontology.property_values.service import (
        sync_entity_property_values,
    )

    entities = []
    for properties in statics:
        name = str(properties[spec["canonical_name"]])
        entity = entity_model(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type=spec["type"],
            canonical_name=name,
            aliases=[name],
            properties=dict(properties),
            mention_count=1,
            context_summary="",
        )
        session.add(entity)
        entities.append(entity)
    session.flush()
    for entity in entities:
        sync_entity_property_values(session, entity)
    session.commit()
    return entities


def _publish_series(session, project, spec, entities, rows) -> None:
    """Create the mapping, sources and coverage a materialization would, then build the caches."""
    from backend.models.base import utcnow
    from backend.models.tables.data_tables import DataTable
    from backend.models.tables.tabular_ontology import (
        TabularOntologyMapping,
        TabularOntologyMaterializationRun,
    )
    from backend.models.tables.tabular_timeseries_sources import (
        EntityTimeSeriesPropertyDefinition,
        EntityTimeSeriesSourceRef,
        EntityTimeSeriesSourceRefCoverage,
    )
    from backend.models.tables.transactions import DataTableTransaction
    from backend.modules.ontology.tabular_mapping.materialization.time_series_contract import (
        definition_fingerprint,
    )
    from backend.modules.ontology.timeseries import cache_normalized
    from backend.modules.ontology.timeseries.cache_normalized import rebuild_normalized_cache

    series = spec["series"]
    identity = series["identity_property"]
    stamp_column = series["timestamp_column"]
    now = utcnow()
    sample_identity = entities[0].properties[identity]
    table = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name=series["mapping_name"],
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {
                "name": identity,
                "type": "BIGINT" if isinstance(sample_identity, int) else "VARCHAR",
            },
            {"name": stamp_column, "type": "TIMESTAMP"},
            *[
                {"name": p["name"], "type": "VARCHAR" if p["type"] == "string" else "DOUBLE"}
                for p in series["properties"]
            ],
        ],
    )
    session.add(table)
    session.flush()
    tx = DataTableTransaction(
        datatable_id=table.id,
        tenant_id=project.tenant_id,
        transaction_type="snapshot",
        parquet_object_key="loadtest/synthetic.parquet",
        committed_at=now,
        idempotency_key=str(uuid.uuid4()),
    )
    session.add(tx)
    session.flush()
    table.live_transaction_id = tx.id
    time_series = [
        {
            "property": p["name"],
            "value_column": p["name"],
            "timestamp_column": stamp_column,
            "value_type": p["type"],
            "shadow": p.get("shadow", "latest"),
        }
        for p in series["properties"]
    ]
    config = {
        "identity_columns": [identity],
        "name_column": spec["canonical_name"],
        "aggregation": "time_series",
        "property_mappings": [],
        "time_series_properties": time_series,
    }
    mapping = TabularOntologyMapping(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        name=series["mapping_name"],
        mapping_config=config,
        schema_fingerprint="loadtest",
        created_at=now,
        updated_at=now,
    )
    session.add(mapping)
    session.flush()
    run = TabularOntologyMaterializationRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        source_transaction_id=tx.id,
        schema_fingerprint="loadtest",
        status="completed",
        completed_at=now,
        created_at=now,
    )
    session.add(run)
    session.flush()
    fingerprint = definition_fingerprint(time_series)
    for item in time_series:
        session.add(
            EntityTimeSeriesPropertyDefinition(
                project_id=project.id,
                tenant_id=project.tenant_id,
                mapping_id=mapping.id,
                definition_fingerprint=fingerprint,
                property_name=item["property"],
                value_column=item["value_column"],
                timestamp_column=item["timestamp_column"],
                value_type=item["value_type"],
                shadow=item["shadow"],
            )
        )
    for entity in entities:
        value = entity.properties[identity]
        key = str(value)
        session.add(
            EntityTimeSeriesSourceRef(
                project_id=project.id,
                tenant_id=project.tenant_id,
                mapping_id=mapping.id,
                datatable_id=table.id,
                entity_id=entity.id,
                definition_fingerprint=fingerprint,
                identity_filter_key=key,
                identity_filter={identity: value},
            )
        )
    session.add(
        EntityTimeSeriesSourceRefCoverage(
            project_id=project.id,
            tenant_id=project.tenant_id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            definition_fingerprint=fingerprint,
            source_count=len(entities),
            definition_count=len(time_series),
        )
    )
    session.commit()

    arrow = _arrow_table(spec, rows)

    @contextmanager
    def synthetic_source(*_args, **_kwargs):
        yield arrow

    original = cache_normalized.mapped_source
    cache_normalized.mapped_source = synthetic_source
    try:
        result = rebuild_normalized_cache(
            session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
        )
        session.commit()
    finally:
        cache_normalized.mapped_source = original
    print(
        f"  {series['mapping_name']}: {len(rows)} source rows, "
        f"{result.rows_written} cache rows, {result.observations} observations",
        flush=True,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", required=True, type=Path)
    parser.add_argument("--scale", type=float, default=1.0, help="multiply every entity count")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args(argv)

    from backend.app_database import session_factory, sync_database_url

    local_only(sync_database_url)
    scenario = yaml.safe_load(args.scenario.read_text())
    if "seed" not in scenario:
        raise SeedError(f"{args.scenario} has no 'seed' block")
    with session_factory() as session:
        seed(session, scenario["seed"], args.scale, args.seed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
