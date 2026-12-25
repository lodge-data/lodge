"""Unit coverage for inferred relationship model output parsing."""

from __future__ import annotations

import pytest

from backend.modules.ontology.inferred_relationships.projectors import (
    parse_relationship_inference_output,
)

pytestmark = pytest.mark.unit


def test_model_output_schema_validation_rejects_malformed_json() -> None:
    with pytest.raises(Exception, match="relationship_exists"):
        parse_relationship_inference_output('{"confidence": 0.9, "rationale": "x"}')


def test_model_output_accepts_review_evidence_summary() -> None:
    result = parse_relationship_inference_output(
        {
            "relationship_exists": True,
            "confidence": 0.93,
            "rationale": "Supported by profile evidence.",
            "evidence_summary": "Ada is identified as working at Lovelace Lab.",
            "properties": {"role": "researcher"},
        }
    )

    assert result.evidence_summary == "Ada is identified as working at Lovelace Lab."
