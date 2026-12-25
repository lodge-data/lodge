from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.projects.projects import Project
from backend.modules.ontology.property_provenance.compaction import (
    compact_tabular_property_source_locators,
)
from backend.modules.ontology.tabular_mapping.materialization.property_provenance import (
    datatable_row_source_locator,
)


def test_datatable_row_source_locator_omits_redundant_cell_context() -> None:
    assert datatable_row_source_locator(row_key="row-1") == {"row_key": "row-1"}


def test_compact_tabular_property_source_locators(
    db_session: Session,
    project: Project,
) -> None:
    compactable_id = uuid.uuid4()
    preserved_id = uuid.uuid4()
    db_session.add(
        _property_provenance(
            compactable_id,
            project_id=project.id,
            source_locator={
                "row_key": "row-1",
                "identity": {"nct_id": "NCT00000001"},
                "cell": {"row_key": "row-1", "column": "brief_title"},
                "transaction_id": str(uuid.uuid4()),
            },
            source_columns=["brief_title"],
            identity_values={"nct_id": "NCT00000001"},
            source_transaction_id=None,
        )
    )
    db_session.add(
        _property_provenance(
            preserved_id,
            project_id=project.id,
            source_locator={
                "row_key": "row-2",
                "identity": {"nct_id": "NCT00000002"},
                "cell": {"row_key": "row-2", "column": "brief_title"},
            },
            source_columns=[],
            identity_values={"nct_id": "NCT00000002"},
            source_transaction_id=None,
        )
    )
    db_session.flush()

    dry_run = compact_tabular_property_source_locators(
        db_session,
        project_id=project.id,
        dry_run=True,
    )
    assert dry_run.candidate_rows == 1
    assert dry_run.rows_compacted == 0

    result = compact_tabular_property_source_locators(
        db_session,
        project_id=project.id,
        batch_size=1,
    )
    assert result.candidate_rows == 1
    assert result.rows_compacted == 1
    assert result.batches == 1

    compacted = db_session.get(OntologyPropertyProvenance, compactable_id)
    preserved = db_session.get(OntologyPropertyProvenance, preserved_id)
    assert compacted is not None
    assert preserved is not None
    assert compacted.source_locator == {"row_key": "row-1"}
    assert compacted.source_columns == ["brief_title"]
    assert compacted.identity_values == {"nct_id": "NCT00000001"}
    assert preserved.source_locator is not None
    assert "cell" in preserved.source_locator


def test_property_source_locator_compaction_respects_max_batches(
    db_session: Session,
    project: Project,
) -> None:
    for row_key in ("row-1", "row-2"):
        db_session.add(
            _property_provenance(
                uuid.uuid4(),
                project_id=project.id,
                source_locator={
                    "row_key": row_key,
                    "identity": {"id": row_key},
                    "columns": ["name"],
                },
                source_columns=["name"],
                identity_values={"id": row_key},
                source_transaction_id=None,
            )
        )
    db_session.flush()

    result = compact_tabular_property_source_locators(
        db_session,
        batch_size=1,
        max_batches=1,
    )

    assert result.candidate_rows == 2
    assert result.rows_compacted == 1
    remaining = compact_tabular_property_source_locators(db_session, dry_run=True)
    assert remaining.candidate_rows == 1


def _property_provenance(
    row_id: uuid.UUID,
    *,
    project_id: uuid.UUID | None = None,
    source_locator: dict,
    source_columns: list[str],
    identity_values: dict,
    source_transaction_id: uuid.UUID | None,
) -> OntologyPropertyProvenance:
    return OntologyPropertyProvenance(
        id=row_id,
        project_id=project_id or uuid.uuid4(),
        target_kind="entity_property",
        entity_id=None,
        relationship_id=None,
        property_name="canonical_name",
        value_fingerprint="fingerprint",
        value_type="string",
        source_kind="datatable",
        source_id=uuid.uuid4(),
        source_locator=source_locator,
        output_locator={"property": "canonical_name"},
        mapping_id=None,
        materialization_run_id=None,
        source_transaction_id=source_transaction_id,
        source_columns=source_columns,
        identity_values=identity_values,
        emitter={"kind": "system", "tool_name": "tabular_ontology.materialize"},
        status="active",
    )
