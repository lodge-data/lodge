"""Structured evaluation evidence survives publication without NumPy display truncation."""

import json

import numpy as np
import pandas as pd

from backend.modules.modeling.evaluation_contracts import EvaluationExamples
from backend.modules.modeling.evaluation_output import prepare_evaluation_output


def test_complete_nested_arrays_and_sanitized_column_mappings():
    values = np.arange(5000, dtype=float)
    frame = pd.DataFrame(
        {
            "Case ID": ["case"],
            "Predicted events": [values],
            "Actual events": [
                {"times": np.array([1.25, np.nan]), "label": "<unsafe>", "scalar": np.int64(12)}
            ],
            "Category": ["[1, 2]"],
            "Video ID": ["video"],
        }
    )
    mapping = EvaluationExamples.model_validate(
        {
            "schema_version": 1,
            "case_id_column": "Case ID",
            "context_columns": ["Category"],
            "comparisons": [
                {"label": "Events", "prediction": "Predicted events", "actual": "Actual events"}
            ],
            "media": {"kind": "video", "asset_column": "Video ID"},
        }
    )
    published, mapped, structured = prepare_evaluation_output(frame, mapping)
    assert json.loads(published.iloc[0]["predicted_events"]) == values.tolist()
    assert json.loads(published.iloc[0]["actual_events"]) == {
        "times": [1.25, None],
        "label": "<unsafe>",
        "scalar": 12,
    }
    assert published.iloc[0]["category"] == "[1, 2]"
    assert structured == ["predicted_events", "actual_events"]
    assert mapped.case_id_column == "case_id"
    assert mapped.comparisons[0].actual == "actual_events"
    assert mapped.context_columns == ["category"]
    assert mapped.media.asset_column == "video_id"


def test_scalar_evaluation_needs_no_media():
    frame = pd.DataFrame({"prediction": [0], "answer": [1]})
    mapping = EvaluationExamples.model_validate(
        {
            "schema_version": 1,
            "comparisons": [{"label": "Count", "prediction": "prediction", "actual": "answer"}],
        }
    )
    published, mapped, structured = prepare_evaluation_output(frame, mapping)
    assert published.to_dict(orient="records") == [{"prediction": 0, "answer": 1}]
    assert mapped.media is None
    assert structured == []
