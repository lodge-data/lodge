"""Regression coverage for exec_project_sql's JSON-safe row payloads."""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, time
from decimal import Decimal

from backend.core.agent.sql_exec.tool import _json_safe_value


def test_json_safe_value_normalizes_database_scalars() -> None:
    value = {
        "decimal": Decimal("141.75"),
        "date": date(2026, 5, 6),
        "datetime": datetime(2026, 5, 6, 1, 27, 39),
        "time": time(1, 27, 39),
        "uuid": uuid.UUID("a0000151-0000-4000-8000-000000000151"),
        "bytes": b"bitcoin",
        "nested": [{"total": Decimal("1.20")}],
    }

    result = _json_safe_value(value)

    json.dumps(result)
    assert result == {
        "decimal": "141.75",
        "date": "2026-05-06",
        "datetime": "2026-05-06T01:27:39",
        "time": "01:27:39",
        "uuid": "a0000151-0000-4000-8000-000000000151",
        "bytes": "bitcoin",
        "nested": [{"total": "1.20"}],
    }
