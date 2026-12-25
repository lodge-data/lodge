"""ID-less tabular datasets: junk identity columns, internal-row-id fallback,
and lenient inferred identifier claims.

A spreadsheet exported without headers surfaces its row-index column as
``unnamed_0``. That column must never be proposed as identity or become an
identifier claim, and a table with no usable identity column at all must
still map by falling back to the ingestion-internal row id.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyProfile
from backend.modules.ontology.identity_resolution.types import (
    InvalidResolutionContractError,
)
from backend.modules.ontology.tabular_mapping.common import (
    is_headerless_export_column,
    schema_fingerprint,
)
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    compile_tabular_identifier_claim_specs,
)
from backend.modules.ontology.tabular_mapping.identifiers.namespaces import (
    identifier_namespaces_for_claim_specs,
)
from backend.modules.ontology.tabular_mapping.identifiers.types import (
    TabularIdentifierClaimSpec,
)
from backend.modules.ontology.tabular_mapping.profile import (
    _choose_identity,
    _choose_name_column,
)
from backend.modules.ontology.tabular_mapping.validation.core import (
    validate_tabular_ontology_mapping,
)

pytestmark = pytest.mark.unit


def _profile(
    column_profiles: list[dict[str, object]],
    candidate_keys: list[dict[str, object]] | None = None,
) -> TabularOntologyProfile:
    return TabularOntologyProfile(
        id=uuid.uuid4(),
        tenant_id=None,
        project_id=uuid.uuid4(),
        datatable_id=uuid.uuid4(),
        source_transaction_id=None,
        schema_fingerprint="fp",
        profile_fingerprint="fp",
        row_count=0,
        column_profiles=column_profiles,
        candidate_keys=candidate_keys or [],
        candidate_relationships=[],
        warnings=[],
    )


def _plain_datatable(columns: list[str]) -> DataTable:
    return DataTable(
        display_name="Orders",
        pg_table_name="data_orders",
        columns=[{"name": name, "type": "TEXT"} for name in columns],
        row_count=0,
        source_filename="orders.csv",
    )


def test_is_headerless_export_column_matches_unnamed_variants() -> None:
    assert is_headerless_export_column("unnamed_0")
    assert is_headerless_export_column("Unnamed_12")
    assert is_headerless_export_column("unnamed")
    assert not is_headerless_export_column("unnamed_supplier")
    assert not is_headerless_export_column("customer_id")


def test_choose_identity_skips_headerless_column_in_distinct_ranking() -> None:
    profile = _profile(
        [
            {"name": "unnamed_0", "distinct_rate": 1.0},
            {"name": "customer", "distinct_rate": 0.6},
        ]
    )
    datatable = _plain_datatable(["unnamed_0", "customer"])
    assert _choose_identity(profile, datatable) == ["customer"]


def test_choose_identity_skips_headerless_candidate_key() -> None:
    profile = _profile(
        [
            {"name": "unnamed_0", "distinct_rate": 1.0},
            {"name": "customer", "distinct_rate": 0.6},
        ],
        candidate_keys=[{"columns": ["unnamed_0"]}],
    )
    datatable = _plain_datatable(["unnamed_0", "customer"])
    assert _choose_identity(profile, datatable) == ["customer"]


def test_choose_identity_falls_back_to_internal_row_id() -> None:
    profile = _profile([{"name": "unnamed_0", "distinct_rate": 1.0}])
    datatable = _plain_datatable(["unnamed_0"])
    assert _choose_identity(profile, datatable) == [INTERNAL_ROW_ID_COLUMN]


def test_choose_name_column_never_returns_synthetic_identity() -> None:
    profile = _profile([{"name": "unnamed_0", "property_type": "number"}])
    assert _choose_name_column(profile, [INTERNAL_ROW_ID_COLUMN]) is None
    assert _choose_name_column(profile, ["unnamed_0"]) is None


def test_inferred_claims_skip_synthetic_identity_columns() -> None:
    specs = compile_tabular_identifier_claim_specs(
        {
            "entity_type": "customer",
            "identity_columns": [INTERNAL_ROW_ID_COLUMN, "unnamed_0", "orcid"],
        }
    )
    assert [spec.namespace_name for spec in specs] == ["orcid"]
    assert all(spec.inferred for spec in specs)


def test_inferred_unknown_namespace_is_dropped_not_fatal(
    db_session: Session,
    project: Project,
) -> None:
    specs = [
        TabularIdentifierClaimSpec(
            namespace_name="customer_number",
            column="customer_number",
            confidence=1.0,
            inferred=True,
        )
    ]
    namespaces = identifier_namespaces_for_claim_specs(
        db_session,
        tenant_id=project.tenant_id,
        specs=specs,
    )
    assert "customer_number" not in namespaces


def test_explicit_unknown_namespace_raises_actionable_error(
    db_session: Session,
    project: Project,
) -> None:
    specs = [
        TabularIdentifierClaimSpec(
            namespace_name="unnamed_0",
            column="unnamed_0",
            confidence=1.0,
        )
    ]
    with pytest.raises(InvalidResolutionContractError) as exc:
        identifier_namespaces_for_claim_specs(
            db_session,
            tenant_id=project.tenant_id,
            specs=specs,
        )
    message = str(exc.value)
    assert "unknown identity namespace" in message
    assert "Registered namespaces" in message
    assert "header-less" in message


def test_mapping_with_internal_row_id_identity_validates(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="order_line",
            display_name="Order line",
            properties=[],
        )
    )
    datatable = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Order lines",
        pg_table_name=f"data_{uuid.uuid4().hex[:16]}",
        columns=[
            # Mirrors a real ingested table: the schema snapshot includes
            # the stamped internal row id alongside the source columns.
            {"name": INTERNAL_ROW_ID_COLUMN, "type": "TEXT"},
            {"name": "unnamed_0", "type": "TEXT"},
            {"name": "item", "type": "TEXT"},
        ],
        row_count=1,
        source_filename="order_lines.csv",
    )
    db_session.add(datatable)
    db_session.commit()
    db_session.refresh(datatable)

    validation = validate_tabular_ontology_mapping(
        db_session,
        datatable=datatable,
        tenant_id=project.tenant_id,
        mapping_config={
            "entity_type": "order_line",
            "display_name": "Order line",
            "aggregation": "row_per_entity",
            "identity_columns": [INTERNAL_ROW_ID_COLUMN],
            "name_column": "item",
            "property_mappings": [],
            "relationship_mappings": [],
            # This test is about identity via the internal row id, not about
            # what the entity carries. `unnamed_0` is left unmapped on
            # purpose, which the no-facts guard would otherwise refuse.
            "allow_no_property_mappings": True,
            "schema_fingerprint": schema_fingerprint(datatable),
        },
    )
    assert validation.identity_columns == [INTERNAL_ROW_ID_COLUMN]
