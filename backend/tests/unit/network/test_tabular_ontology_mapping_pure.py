"""Pure guards for tabular ontology mapping semantics."""

from __future__ import annotations

import uuid

import pytest

from backend.core.tables.storage.tiered_read import TieredReadError
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping import (
    MappingValidationError,
    _candidate_keys,
    _ensure_same_tabular_scope,
    _row_key,
    schema_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_filter_key,
)
from backend.modules.ontology.tabular_mapping.validation.core import (
    _validate_source_identity_definition,
)


def _datatable(**overrides) -> DataTable:
    values = {
        "id": uuid.UUID("00000000-0000-0000-0000-000000000001"),
        "project_id": uuid.UUID("00000000-0000-0000-0000-000000000002"),
        "display_name": "Accounts",
        "pg_table_name": "dt_accounts",
        "columns": [
            {"name": "account_id", "type": "TEXT"},
            {"name": "account_name", "type": "TEXT"},
        ],
        "row_count": 10,
        "source_filename": "accounts.csv",
    }
    values.update(overrides)
    return DataTable(**values)


def test_schema_fingerprint_changes_only_with_structural_schema() -> None:
    base = _datatable()
    same = _datatable()
    changed_columns = _datatable(
        columns=[
            {"name": "account_id", "type": "TEXT"},
            {"name": "account_name", "type": "TEXT"},
            {"name": "region", "type": "TEXT"},
        ]
    )
    changed_transaction = _datatable(live_transaction_id=uuid.uuid4())
    changed_row_count = _datatable(row_count=11)
    changed_pk = _datatable(pk_columns=["account_id"])

    assert schema_fingerprint(base) == schema_fingerprint(same)
    assert schema_fingerprint(base) != schema_fingerprint(changed_columns)
    assert schema_fingerprint(base) != schema_fingerprint(changed_pk)
    assert schema_fingerprint(base) == schema_fingerprint(changed_transaction)
    assert schema_fingerprint(base) == schema_fingerprint(changed_row_count)


def test_row_key_is_stable_across_mapping_versions_for_same_source_identity() -> None:
    datatable_id = uuid.UUID("00000000-0000-0000-0000-000000000001")
    identity = {"account_id": "acct-123"}

    assert _row_key(datatable_id, identity) == _row_key(datatable_id, dict(identity))
    assert _row_key(datatable_id, identity) != _row_key(uuid.uuid4(), identity)
    assert _row_key(datatable_id, identity) != _row_key(datatable_id, {"account_id": "acct-456"})


def test_time_series_identity_filter_key_is_unambiguous_and_bounded() -> None:
    assert _identity_filter_key({"a": "1|b=2"}) != _identity_filter_key({"a": "1", "b": "2"})
    assert len(_identity_filter_key({"long": "x" * 1_000})) <= 512


def test_candidate_keys_prefer_unique_non_null_id_columns() -> None:
    candidates = _candidate_keys(
        [
            {
                "name": "account_id",
                "non_null_count": 100,
                "distinct_non_null_count": 100,
            },
            {
                "name": "region",
                "non_null_count": 100,
                "distinct_non_null_count": 4,
            },
        ],
        row_count=100,
    )

    assert candidates[0]["columns"] == ["account_id"]
    assert "unique_non_null" in candidates[0]["reasons"]
    assert "id_name" in candidates[0]["reasons"]


def test_candidate_relationships_skip_unreadable_target_tables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import pyarrow as pa

    from backend.core.tables.duckdb import open_duckdb_arrow_session
    from backend.modules.ontology.tabular_mapping import profile as profile_mod

    source = _datatable(pg_table_name="data_00000001_accounts")
    target = _datatable(
        id=uuid.UUID("00000000-0000-0000-0000-000000000003"),
        display_name="Account Directory",
        pg_table_name="data_00000003_account_directory",
    )

    def unreadable_target(*_args, **_kwargs):
        raise TieredReadError("target table is missing")

    monkeypatch.setattr(profile_mod, "_project_tables", lambda *_args, **_kwargs: [target])
    monkeypatch.setattr(profile_mod, "latest_tabular_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(profile_mod, "read_datatable_sample", unreadable_target)
    with open_duckdb_arrow_session(source.pg_table_name, pa.table({"account_id": ["a"]})) as duck:
        candidates = profile_mod._candidate_relationships(
            object(),
            datatable=source,
            tenant_id=None,
            column_profiles=[{"name": "account_id", "distinct_non_null_count": 10}],
            duck=duck,
        )
    assert candidates == []


def test_relationship_target_scope_rejects_cross_project_targets() -> None:
    source_project_id = uuid.UUID("00000000-0000-0000-0000-000000000002")
    other_project_id = uuid.UUID("00000000-0000-0000-0000-000000000003")
    tenant_id = uuid.UUID("00000000-0000-0000-0000-000000000004")

    try:
        _ensure_same_tabular_scope(
            source_project_id=source_project_id,
            source_tenant_id=tenant_id,
            target_project_id=other_project_id,
            target_tenant_id=tenant_id,
            label="target_mapping_id",
        )
    except MappingValidationError as exc:
        assert "different project or tenant" in str(exc)
    else:
        raise AssertionError("cross-project relationship target was accepted")


def test_blank_identity_namespace_is_reported_as_mapping_validation() -> None:
    with pytest.raises(MappingValidationError, match="unknown identity namespace"):
        _validate_source_identity_definition(
            {
                "entity_type": "food_facility",
                "identity_columns": ["establishment_id"],
                "identity_resolution": {
                    "strategy": "deterministic_only",
                    "identifier_claims": [
                        {
                            "role": "entity_unique",
                            "column": "establishment_id",
                            "namespace": "",
                        }
                    ],
                },
            }
        )
