from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.compiled_rows import (
    can_compile_new_bundled_rows,
)


@pytest.mark.parametrize(
    ("label", "overrides", "expected"),
    [
        ("bundled row", {}, True),
        ("legacy ledger", {"relationship_ledger_mode": "legacy"}, False),
        ("latest aggregation", {"aggregation": "latest_per_identity"}, True),
        (
            "latest without recency invariant",
            {"aggregation": "latest_per_identity", "missing_recency": True},
            False,
        ),
        ("property provenance", {"property_provenance_mode": "property"}, False),
        ("entities-only context", {"relationship_projection_enabled": False}, False),
        ("branch mismatch", {"branch_mismatch": True}, False),
    ],
)
def test_compiler_eligibility_matrix_never_silently_selects_orm(
    label: str,
    overrides: dict[str, object],
    expected: bool,
) -> None:
    del label
    branch_id = uuid.uuid4()
    relationship_branch_id = uuid.uuid4() if overrides.get("branch_mismatch") else branch_id
    aggregation = str(overrides.get("aggregation", "row_per_entity"))
    validation = MappingValidation(
        entity_type="person",
        identity_columns=["id"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
        aggregation=aggregation,
        property_provenance_mode=str(overrides.get("property_provenance_mode", "row")),
        latest_recency_column=(
            None
            if overrides.get("missing_recency")
            else "updated_at"
            if aggregation == "latest_per_identity"
            else None
        ),
    )

    assert (
        can_compile_new_bundled_rows(
            relationship_ledger_mode=str(overrides.get("relationship_ledger_mode", "bundled")),
            validation=validation,
            mapping_id=uuid.uuid4(),
            projection_envelope=SimpleNamespace(project_branch_id=branch_id),
            relationship_projection_envelope=SimpleNamespace(
                project_branch_id=relationship_branch_id
            ),
            relationship_projection_enabled=bool(
                overrides.get("relationship_projection_enabled", True)
            ),
            resolved_relationship_mappings=[],
            ts_shadow_by_row_key=None,
            priors_owned_by_branch=lambda: True,
        )
        is expected
    )


def test_latest_indexed_direct_relationship_stays_compiled() -> None:
    branch_id = uuid.uuid4()
    mapping_id = uuid.uuid4()
    relationship = {
        "source_columns": ["target_id"],
        "target_identity_columns": ["id"],
        "relationship_type": "plays_for",
        "unresolved_target_policy": "skip",
    }
    validation = MappingValidation(
        entity_type="game",
        identity_columns=["id"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[relationship],
        aggregation="latest_per_identity",
        property_provenance_mode="row",
        latest_recency_column="updated_at",
    )
    resolved = SimpleNamespace(
        relationship=relationship,
        target_mapping=SimpleNamespace(id=uuid.uuid4()),
        join_targets=None,
        direct_target_entities_by_identity={},
    )

    assert can_compile_new_bundled_rows(
        relationship_ledger_mode="bundled",
        validation=validation,
        mapping_id=mapping_id,
        projection_envelope=SimpleNamespace(project_branch_id=branch_id),
        relationship_projection_envelope=SimpleNamespace(project_branch_id=branch_id),
        relationship_projection_enabled=True,
        resolved_relationship_mappings=[resolved],
        ts_shadow_by_row_key=None,
        priors_owned_by_branch=lambda: True,
    )
