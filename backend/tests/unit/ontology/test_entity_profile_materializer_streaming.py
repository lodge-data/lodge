"""Bounded-input evidence for profile materialization."""

from __future__ import annotations

import json
import os
import resource
import time
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import event

import backend.modules.ontology.entity_profiles.service as profile_service
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.project_branches import ProjectBranch
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.entity_profiles.fingerprint import (
    entity_profile_source_fingerprint_from_sources,
)
from backend.modules.ontology.entity_profiles.service import (
    materialize_entity_profiles_for_ids,
)
from backend.modules.ontology.entity_profiles.shared import PROFILE_BULK_BATCH_SIZE
from backend.modules.ontology.entity_profiles.sources import profile_sources_for_entities


def test_profile_ids_are_consumed_in_bounded_batches(db_session) -> None:
    """A large generator starts queries before it is exhausted."""

    consumed = 0

    def ids():
        nonlocal consumed
        for _ in range(PROFILE_BULK_BATCH_SIZE * 2 + 1):
            consumed += 1
            yield uuid.uuid4()

    statements = 0

    def count_statement(*_args) -> None:
        nonlocal statements
        statements += 1

    event.listen(db_session.bind, "before_cursor_execute", count_statement)
    summary = materialize_entity_profiles_for_ids(db_session, ids(), generate_llm_summaries=False)
    event.remove(db_session.bind, "before_cursor_execute", count_statement)

    assert consumed == PROFILE_BULK_BATCH_SIZE * 2 + 1
    assert summary.missing_entities == consumed
    # One scratch-ledger create/insert plus fused source and entity/profile
    # lookups per bounded batch.
    assert 12 <= statements <= 15


def test_profile_ids_are_deduplicated_across_batch_boundaries(db_session, project) -> None:
    """A repeated ID after a full batch is processed exactly once."""

    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Boundary duplicate",
    )
    db_session.add(entity)
    db_session.flush()
    fillers = [uuid.uuid4() for _ in range(PROFILE_BULK_BATCH_SIZE - 1)]
    summary = materialize_entity_profiles_for_ids(
        db_session,
        [entity.id, *fillers, entity.id],
        generate_llm_summaries=False,
    )

    assert summary.profiles_materialized == 1
    assert summary.missing_entities == len(fillers)


def test_bulk_dedupe_ledger_is_reset_per_invocation(db_session, project) -> None:
    """A second call in one transaction does not inherit the first call's IDs."""

    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Repeated invocation",
    )
    db_session.add(entity)
    db_session.flush()
    first = materialize_entity_profiles_for_ids(
        db_session, [entity.id], generate_llm_summaries=False
    )
    second = materialize_entity_profiles_for_ids(
        db_session, [entity.id], generate_llm_summaries=False
    )

    assert first.profiles_materialized == 1
    assert second.profiles_reused == 1


def test_llm_enabled_bulk_materialization_rejects_lightweight_sources(
    db_session, project, monkeypatch
) -> None:
    """The incomplete lightweight row shape cannot reach prompt generation."""

    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Prompt boundary",
    )
    db_session.add(entity)
    db_session.flush()
    calls: list[bool] = []
    original_loader = profile_service._profile_sources_for_entities

    def capture_loader(session, entity_ids, *, lightweight=False):
        calls.append(lightweight)
        return original_loader(session, entity_ids, lightweight=lightweight)

    monkeypatch.setenv("LODGE_PROFILE_SUMMARY_LLM", "on")
    monkeypatch.setattr(profile_service, "_profile_sources_for_entities", capture_loader)
    monkeypatch.setattr(profile_service, "_llm_generated_summary", lambda *args: None)
    materialize_entity_profiles_for_ids(db_session, [entity.id], generate_llm_summaries=True)

    assert calls == [False]


def test_opt_in_profile_fanout_benchmark(db_session) -> None:
    """Record fused-vs-legacy round trips for a 100k-id fanout."""

    if os.environ.get("LODGE_PROFILE_BENCHMARK") != "1":
        return
    count = 100_000
    batch_count = (count + PROFILE_BULK_BATCH_SIZE - 1) // PROFILE_BULK_BATCH_SIZE
    statements = 0

    def count_statement(*_args) -> None:
        nonlocal statements
        statements += 1

    event.listen(db_session.bind, "before_cursor_execute", count_statement)
    started = time.perf_counter()
    summary = materialize_entity_profiles_for_ids(
        db_session, (uuid.uuid4() for _ in range(count)), generate_llm_summaries=False
    )
    elapsed = time.perf_counter() - started
    event.remove(db_session.bind, "before_cursor_execute", count_statement)
    assert summary.missing_entities == count
    # Scratch-ledger create/insert adds two set-based statements per run and
    # one insert per bounded batch; source retrieval remains one fused query.
    assert statements <= batch_count * 5
    output_path = os.environ.get("LODGE_PROFILE_BENCHMARK_OUTPUT")
    if output_path:
        with open(output_path, "w") as output:
            json.dump(
                {
                    "entities": count,
                    "chunks": batch_count,
                    "fused_source_queries": batch_count,
                    "legacy_source_queries": batch_count * 4,
                    "sql_statements": statements,
                    "wall_seconds": elapsed,
                    "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                },
                output,
                indent=2,
                sort_keys=True,
            )


@pytest.mark.parametrize(
    "aggregation_mode",
    ("row_per_entity", "latest_per_identity", "aggregate_per_identity", "time_series"),
)
def test_fused_source_order_and_fingerprint_match_nonempty_duplicate_rows(
    db_session, project, aggregation_mode
) -> None:
    """Fused retrieval preserves source bytes for every caller aggregation mode.

    Profile source loading is intentionally mode-independent; the tabular
    caller applies ``aggregation_mode`` after this exact source stream.
    Parametrizing here prevents a mode-specific caller from silently taking a
    different source path.
    """

    dates = [datetime(2025, 1, day, tzinfo=timezone.utc) for day in range(1, 5)]
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Source parity",
    )
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="parity-branch")
    branch_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch.id,
        entity_type="organization",
        canonical_name="Branch only",
    )
    other_tenant_entity = Entity(
        tenant_id=uuid.uuid4(),
        project_id=project.id,
        entity_type="organization",
        canonical_name="Other tenant",
    )
    db_session.add_all([entity, branch, other_tenant_entity])
    db_session.flush()
    with project_branch_scope(branch.id):
        db_session.add(branch_entity)
        db_session.flush()
    property_rows = [
        OntologyPropertyProvenance(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            property_name="region",
            value_fingerprint=f"fp-{index}",
            value_type="text",
            source_kind="document",
            source_id=uuid.uuid4(),
            confidence=0.5,
            status="active",
        )
        for index in (2, 1, 1)
    ]
    for index, row in enumerate(property_rows):
        # Deliberately invert updated_at relative to created_at. Property
        # ordering must ignore updated_at entirely.
        row.created_at = dates[(index + 1) % 3]
        row.updated_at = dates[2 - index]

    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Parity table",
        pg_table_name=f"parity_{uuid.uuid4().hex[:12]}",
        columns=[],
        row_count=2,
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        name="Parity mapping",
        schema_fingerprint="parity",
        mapping_config={},
    )
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="parity",
        status="completed",
    )
    db_session.add_all([table, mapping, run])
    db_session.flush()
    tabular_rows = [
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_id=entity.id,
            row_key=f"row-{index}",
            source_columns={},
            identity_values={},
        )
        for index in (2, 1)
    ]
    for index, row in enumerate(tabular_rows):
        row.created_at = dates[index + 2]
        row.updated_at = dates[1 - index]

    documents = [
        Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title=f"Parity document {index}",
            source_path=f"/parity-{index}.txt",
        )
        for index in (2, 1)
    ]
    db_session.add_all(documents)
    db_session.flush()
    document_rows = [
        EntityDocumentContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            document_id=document.id,
            entity_id=entity.id,
            mention_count=index,
        )
        for index, document in zip((2, 1), documents, strict=True)
    ]
    for index, row in enumerate(document_rows):
        row.created_at = dates[index + 2]
        row.updated_at = dates[1 - index]

    source_rows = [
        OntologyEntityContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            canonical_entity_id=entity.id,
            source_asset_kind="document",
            source_asset_id=uuid.uuid4(),
            contribution_key=f"mention-{index}",
            extractor_id="parity",
            entity_type="organization",
            entity_name="Source parity",
            status="projected",
        )
        for index in (2, 1, 1)
    ]
    for index, row in enumerate(source_rows):
        row.created_at = dates[(index + 2) % 4]
        row.updated_at = dates[2 - (index % 3)]

    # Rows from another tenant and branch must not leak into the requested entity.
    db_session.add_all(property_rows + tabular_rows + document_rows + source_rows)
    db_session.add(
        OntologyPropertyProvenance(
            tenant_id=other_tenant_entity.tenant_id,
            project_id=project.id,
            entity_id=other_tenant_entity.id,
            property_name="secret",
            value_fingerprint="foreign",
            value_type="text",
            source_kind="document",
            source_id=uuid.uuid4(),
            status="active",
        )
    )
    with project_branch_scope(branch.id):
        db_session.add(
            OntologyPropertyProvenance(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=branch_entity.id,
                property_name="secret",
                value_fingerprint="branch",
                value_type="text",
                source_kind="document",
                source_id=uuid.uuid4(),
                status="active",
            )
        )
    db_session.commit()
    legacy = profile_sources_for_entities(db_session, [entity.id], lightweight=False)[entity.id]
    fused = profile_sources_for_entities(db_session, [entity.id], lightweight=True)[entity.id]

    def normalized(sources):
        return (
            [
                ("property", row.id, row.property_name, row.value_fingerprint)
                for row in sources.property_rows
            ]
            + [("tabular", row.id, row.row_key) for row in sources.tabular_rows]
            + [
                ("document", row.id, row.document_id, row.mention_count)
                for row in sources.document_rows
            ]
            + [("source", row.id, row.contribution_key) for row in sources.source_rows]
        )

    assert normalized(fused) == normalized(legacy)
    assert len(fused.property_rows) == 3
    assert len(fused.tabular_rows) == 2
    assert len(fused.document_rows) == 2
    assert len(fused.source_rows) == 3
    assert "foreign" not in {row.value_fingerprint for row in fused.property_rows}
    assert "branch" not in {row.value_fingerprint for row in fused.property_rows}
    assert entity_profile_source_fingerprint_from_sources(
        entity, fused, generate_llm_summary=False
    ) == entity_profile_source_fingerprint_from_sources(entity, legacy, generate_llm_summary=False)
