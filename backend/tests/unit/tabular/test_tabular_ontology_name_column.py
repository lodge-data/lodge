"""Pure-logic tests for ``_choose_name_column``.

The ontology proposer falls back to "first non-identity string column"
when no obvious display-name column exists. Without the timestamp
guard, a connector that emits an ISO-string timestamp column (e.g.
CoinGecko's ``datetime``) ends up labelling every entity with a date
string -- useless for browsing. These tests lock in the guard.
"""

from __future__ import annotations

import uuid

import pytest

from backend.models.tables.tabular_ontology import TabularOntologyProfile
from backend.modules.ontology.tabular_mapping import _choose_name_column

pytestmark = pytest.mark.unit


def _profile(column_specs: list[dict]) -> TabularOntologyProfile:
    """Build a minimal profile from a list of (name, property_type) dicts."""
    return TabularOntologyProfile(
        id=uuid.uuid4(),
        tenant_id=None,
        project_id=uuid.uuid4(),
        datatable_id=uuid.uuid4(),
        source_transaction_id=None,
        schema_fingerprint="fp",
        profile_fingerprint="fp",
        row_count=0,
        column_profiles=column_specs,
        candidate_keys=[],
        candidate_relationships=[],
        warnings=[],
    )


def test_skips_datetime_typed_string_column_in_fallback() -> None:
    profile = _profile(
        [
            {"name": "coin_id", "property_type": "string"},
            {"name": "datetime", "property_type": "string"},
            {"name": "vs_currency", "property_type": "string"},
        ]
    )
    chosen = _choose_name_column(profile, identity_columns=["coin_id"])
    assert chosen == "vs_currency"


def test_prefers_literal_name_column_over_anything_else() -> None:
    profile = _profile(
        [
            {"name": "coin_id", "property_type": "string"},
            {"name": "name", "property_type": "string"},
            {"name": "datetime", "property_type": "string"},
        ]
    )
    chosen = _choose_name_column(profile, identity_columns=["coin_id"])
    assert chosen == "name"


def test_skips_datetime_property_type_even_when_column_name_is_innocent() -> None:
    profile = _profile(
        [
            {"name": "id", "property_type": "string"},
            {"name": "observed_when", "property_type": "datetime"},
            {"name": "label", "property_type": "string"},
        ]
    )
    chosen = _choose_name_column(profile, identity_columns=["id"])
    assert chosen == "label"


def test_skips_columns_ending_in_at_or_ts() -> None:
    profile = _profile(
        [
            {"name": "id", "property_type": "string"},
            {"name": "created_at", "property_type": "string"},
            {"name": "captured_ts", "property_type": "string"},
            {"name": "vs_currency", "property_type": "string"},
        ]
    )
    chosen = _choose_name_column(profile, identity_columns=["id"])
    assert chosen == "vs_currency"


def test_falls_back_to_identity_when_all_strings_are_timestamp_shaped() -> None:
    profile = _profile(
        [
            {"name": "coin_id", "property_type": "string"},
            {"name": "datetime", "property_type": "string"},
            {"name": "timestamp", "property_type": "string"},
        ]
    )
    chosen = _choose_name_column(profile, identity_columns=["coin_id"])
    assert chosen == "coin_id"
