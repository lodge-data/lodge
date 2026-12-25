"""A relationship's valid-time interval is serialized from the policy render.

``render_relationship`` nulls ``valid_from``/``valid_to`` when an object policy
withholds the edge: when a withheld fact held is part of the fact. Three
serializers rendered the edge and then read the interval back off the ORM row,
which put the real dates beside a ``[redacted]`` type. This asks every module that
renders a relationship whether a payload's interval keys read a row attribute.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

pytestmark = pytest.mark.contract

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
_BACKEND = _REPO_ROOT / "backend"
_SKIP_DIRS = {"tests", "__pycache__", ".venv", "node_modules"}
_RENDERER = "backend/modules/ontology/policies/service.py"
_INTERVAL_KEYS = {"valid_from", "valid_to"}


def _row_sourced_interval_sites(source: str) -> list[int]:
    lines: list[int] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Dict):
            continue
        for key, value in zip(node.keys, node.values):
            if not (isinstance(key, ast.Constant) and key.value in _INTERVAL_KEYS):
                continue
            if any(
                isinstance(inner, ast.Attribute) and inner.attr in _INTERVAL_KEYS
                for inner in ast.walk(value)
            ):
                lines.append(value.lineno)
    return lines


def test_no_relationship_serializer_reads_the_interval_off_the_row() -> None:
    offenders: list[str] = []
    for path in _BACKEND.rglob("*.py"):
        rel = path.relative_to(_REPO_ROOT)
        if _SKIP_DIRS & set(rel.parts) or str(rel) == _RENDERER:
            continue
        source = path.read_text()
        if "render_relationship(" not in source:
            continue
        offenders += [f"{rel}:{line}" for line in _row_sourced_interval_sites(source)]
    assert not offenders, (
        "These payloads take valid_from/valid_to from the relationship row in a module "
        f"that renders relationships through policy: {offenders}. Read them from the "
        "render_relationship result so a redacted edge carries the nulled interval."
    )


def test_detection_sees_a_row_sourced_interval() -> None:
    source = (
        "def serialize(relationship, rendered):\n"
        '    return {"valid_from": relationship.valid_from,\n'
        '            "valid_to": rendered.get("valid_to")}\n'
    )
    assert _row_sourced_interval_sites(source) == [2]
