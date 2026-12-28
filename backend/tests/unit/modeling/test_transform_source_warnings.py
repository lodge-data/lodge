"""Python transforms that cannot be traced say so when they are saved and run."""

from __future__ import annotations

import pytest

from backend.models.transforms.validation import transform_source_warnings

pytestmark = pytest.mark.unit

INPUTS = [{"name": "leads", "kind": "datatable", "id": "00000000-0000-4000-8000-000000000001"}]
UNTRACED = "def transform(inputs):\n    return inputs['leads']\n"


def _warnings(source: str, *, kind: str = "python", inputs: list | None = None) -> list[str]:
    return transform_source_warnings(
        kind=kind, source_code=source, inputs=INPUTS if inputs is None else inputs
    )


@pytest.mark.parametrize(
    "source",
    [
        UNTRACED,
        "# TODO: return __lodge_row_sources\n" + UNTRACED,
        'def transform(inputs):\n    """No __lodge_row_sources."""\n    return inputs["leads"]\n',
    ],
)
def test_code_that_never_returns_the_column_is_warned_about(source: str) -> None:
    (warning,) = _warnings(source)
    assert "__lodge_row_sources" in warning
    assert "__row_id" in warning


@pytest.mark.parametrize(
    "source",
    [
        "def transform(inputs):\n"
        "    out = inputs['leads']\n    out['__lodge_row_sources'] = '[]'\n    return out\n",
        "def transform(inputs):\n    return inputs['leads'].assign(__lodge_row_sources='[]')\n",
    ],
)
def test_code_that_returns_the_column_is_not(source: str) -> None:
    assert _warnings(source) == []


def test_sql_empty_code_and_no_inputs_have_nothing_to_name() -> None:
    assert _warnings("SELECT 1", kind="sql") == []
    assert _warnings("") == []
    assert _warnings(UNTRACED, inputs=[]) == []
