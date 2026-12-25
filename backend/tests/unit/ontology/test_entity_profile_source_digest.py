"""Contract tests for bounded profile-source digests."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from typing import Any

import pytest

from backend.modules.ontology.entity_profiles.claims import (
    claim_groups,
    profile_properties,
    profile_provenance_metadata,
)
from backend.modules.ontology.entity_profiles.shared import (
    profile_source_v3_fingerprint,
)

pytestmark = pytest.mark.unit


def _payload() -> dict[str, Any]:
    return {
        "entity": {
            "id": "entity-1",
            "updated_at": "2026-09-04T12:03:00+00:00",
            "properties": {"region": "west"},
        },
        "property_provenance": [
            {
                "id": "property-1",
                "property_name": "region",
                "updated_at": "2026-09-04T12:03:00",
            }
        ],
        "tabular_contributions": [],
        "document_contributions": [],
        "source_contributions": [],
    }


def test_v3_digest_is_order_invariant_within_each_source_section() -> None:
    payload = _payload()
    payload["property_provenance"].extend(
        [
            {"id": "property-2", "value_fingerprint": "two"},
            {"id": "property-3", "value_fingerprint": "three"},
        ]
    )
    changed = deepcopy(payload)
    changed["property_provenance"] = list(reversed(changed["property_provenance"]))
    assert profile_source_v3_fingerprint(payload) == profile_source_v3_fingerprint(changed)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda payload: payload["property_provenance"].__setitem__(
            0, {"id": "property-1", "value_fingerprint": "changed"}
        ),
        lambda payload: payload["property_provenance"].append({"id": "property-2"}),
    ],
)
def test_v3_digest_detects_item_mutations_and_cardinality(mutation: Any) -> None:
    payload = _payload()
    changed = deepcopy(payload)
    mutation(changed)
    assert profile_source_v3_fingerprint(payload) != profile_source_v3_fingerprint(changed)


def test_profile_previews_report_exact_totals_above_each_cap() -> None:
    entity = SimpleNamespace(
        properties={f"property_{index:03d}": index for index in range(205)},
        canonical_name="Acme",
        context_summary="",
    )
    properties = profile_properties(entity)
    rows = [
        SimpleNamespace(
            property_name="aaa_source_value",
            status="active",
            value_fingerprint=f"fingerprint-{index:02d}",
            updated_at=datetime(2026, 1, 1),
            created_at=datetime(2026, 1, 1),
            source_kind="datatable",
            confidence=0.8,
        )
        for index in range(40)
    ]

    groups = claim_groups(entity=entity, profile_properties=properties, property_rows=rows)
    source_group = next(group for group in groups if group["property_name"] == "aaa_source_value")
    metadata = profile_provenance_metadata(
        entity=entity,
        profile_properties=properties,
        property_rows=rows,
    )

    assert len(properties) == 200
    assert metadata == {
        "claim_group_total_count": 203,
        "claim_groups_complete": False,
        "property_total_count": 205,
        "properties_complete": False,
        "property_summaries": {
            "aaa_source_value": {
                "property_name": "aaa_source_value",
                "evidence_count": 40,
                "source_kinds": ["datatable"],
                "has_conflict": True,
                "statuses": ["active"],
                "latest_recorded_at": "2026-01-01T00:00:00",
            }
        },
    }
    assert len(source_group["value_fingerprints"]) == 32
    assert source_group["value_fingerprint_count"] == 40
    assert source_group["value_fingerprints_complete"] is False
