"""Publishable evaluation cells and mappings, without lossy array stringification."""

import json
import math
from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd

from backend.core.tables.ingestion.column_schema import sanitize_and_deduplicate_columns
from backend.modules.modeling.evaluation_contracts import EvaluationExamples


def _json_value(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return _json_value(value.tolist())
    if isinstance(value, np.generic):
        return _json_value(value.item())
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def prepare_evaluation_output(
    frame: pd.DataFrame, evaluation: EvaluationExamples
) -> tuple[pd.DataFrame, EvaluationExamples, list[str]]:
    evaluation.validate_columns(list(frame.columns))
    columns = sanitize_and_deduplicate_columns(list(frame.columns))
    names = dict(zip(frame.columns, columns, strict=True))
    published = frame.copy()
    published.columns = columns
    structured_columns = []
    for column in published.select_dtypes(include="object"):
        if (
            published[column]
            .map(lambda value: isinstance(value, (dict, list, tuple, np.ndarray)))
            .any()
        ):
            structured_columns.append(column)
        published[column] = published[column].map(
            lambda value: (
                json.dumps(_json_value(value), ensure_ascii=False, allow_nan=False)
                if isinstance(value, (dict, list, tuple, np.ndarray))
                else value
            )
        )
    mapping = evaluation.model_dump()
    for comparison in mapping["comparisons"]:
        comparison["prediction"] = names[comparison["prediction"]]
        comparison["actual"] = names[comparison["actual"]]
    if mapping["case_id_column"] is not None:
        mapping["case_id_column"] = names[mapping["case_id_column"]]
    mapping["context_columns"] = [names[column] for column in mapping["context_columns"]]
    if mapping["media"] is not None:
        media = mapping["media"]
        media["asset_column"] = names[media["asset_column"]]
        if media["time_column"] is not None:
            media["time_column"] = names[media["time_column"]]
    return published, EvaluationExamples.model_validate(mapping), structured_columns
