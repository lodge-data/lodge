"""Opt-in high-cardinality benchmark for bulk typed-property indexing."""

from __future__ import annotations

import json
import os
import resource
import time

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.property_values.service import sync_property_values_for_entity_ids

pytestmark = pytest.mark.integration


def test_opt_in_bulk_sync_100k_benchmark(db_session: Session, project: Project) -> None:
    if os.environ.get("LODGE_PROPERTY_INDEX_BENCHMARK") != "1":
        return
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="capacity",
            value_type="number",
        )
    )
    db_session.commit()
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="facility",
            canonical_name=f"Benchmark {index}",
            properties={"capacity": str(index)},
        )
        for index in range(100_000)
    ]
    db_session.add_all(entities)
    db_session.flush()
    statements = 0

    def count_statement(*_args) -> None:
        nonlocal statements
        statements += 1

    event.listen(db_session.bind, "before_cursor_execute", count_statement)
    started = time.perf_counter()
    changed = sync_property_values_for_entity_ids(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_ids=[entity.id for entity in entities],
    )
    elapsed = time.perf_counter() - started
    event.remove(db_session.bind, "before_cursor_execute", count_statement)
    assert changed == 100_000
    output = os.environ.get("LODGE_PROPERTY_INDEX_BENCHMARK_OUTPUT")
    if output:
        with open(output, "w") as handle:
            json.dump(
                {
                    "entities": 100_000,
                    "changed": changed,
                    "chunk_size": 500,
                    "sql_statements": statements,
                    "wall_seconds": elapsed,
                    "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                },
                handle,
                indent=2,
                sort_keys=True,
            )
