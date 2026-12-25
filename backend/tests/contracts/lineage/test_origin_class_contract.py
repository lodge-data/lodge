"""Origin-class contract for provenance operation writers.

The %AI reliability metric is a count over ``ProvenanceOperation`` /
``AssetUnitProvenance`` ``origin_class`` rows, so a misclassified write
silently corrupts the metric. The mutation gateway validates
(emitter kind, origin class) pairs at runtime and a DB CHECK enforces
them for raw SQL; this contract keeps call sites honest at PR time:

- agent code must identify itself with an agent envelope built by the
  blessed constructor (``emitter_from_invocation``) and may only assert
  ``ai_created``;
- non-canonical emitter kinds (the legacy literal ``"user"``) may not
  reappear;
- ``legacy_unattributed`` stays confined to version-restore paths;
- the gateway pairs table and the DB CHECK migration stay in sync.
"""

from __future__ import annotations

import ast
import functools
import re
from pathlib import Path

import pytest

from backend.models.assets.edges import EMITTER_KINDS
from backend.modules.provenance.mutation_gateway import (
    ALLOWED_ORIGIN_CLASSES_BY_EMITTER_KIND,
    DEFAULT_ORIGIN_CLASS_BY_EMITTER_KIND,
)

pytestmark = pytest.mark.unit

_BACKEND_ROOT = Path(__file__).resolve().parents[3]
_REPO_ROOT = _BACKEND_ROOT.parent

_OPERATION_WRITERS = frozenset(
    {
        "create_provenance_operation",
        "record_asset_state_write",
        "record_asset_state_unit_writes",
        "persist_new_docx_revision",
    }
)
_BLESSED_AGENT_EMITTER_CONSTRUCTOR = "emitter_from_invocation"
_AGENT_TREE = "backend/core/agent/"
_LEGACY_UNATTRIBUTED_ALLOWED_TREES = ("backend/modules/versions/",)
_MIGRATION = _BACKEND_ROOT / "migrations" / "versions" / "0316_provenance_origin_class_check.py"


def _iter_source_files() -> list[Path]:
    files = []
    for path in sorted(_BACKEND_ROOT.rglob("*.py")):
        rel = path.relative_to(_REPO_ROOT).as_posix()
        if rel.startswith("backend/tests/") or rel.startswith("backend/migrations/"):
            continue
        files.append(path)
    return files


def _call_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _kw(node: ast.Call, name: str) -> ast.expr | None:
    for keyword in node.keywords:
        if keyword.arg == name:
            return keyword.value
    return None


def _names_constant_or_name(value: ast.expr, *, constant: str, name: str) -> bool:
    if isinstance(value, ast.Constant):
        return value.value == constant
    if isinstance(value, ast.Name):
        return value.id == name
    if isinstance(value, ast.Attribute):
        return value.attr == name
    return False


@functools.lru_cache(maxsize=1)
def _scan_calls() -> tuple[tuple[str, ast.Call], ...]:
    calls: list[tuple[str, ast.Call]] = []
    for path in _iter_source_files():
        rel = path.relative_to(_REPO_ROOT).as_posix()
        tree = ast.parse(path.read_text(), filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                calls.append((rel, node))
    return tuple(calls)


def test_emitter_kind_literals_are_canonical() -> None:
    offenders: list[str] = []
    for rel, node in _scan_calls():
        value = _kw(node, "emitter_kind")
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            if value.value not in EMITTER_KINDS:
                offenders.append(f"{rel}:{node.lineno} emitter_kind={value.value!r}")
    assert not offenders, (
        "emitter_kind must be one of the canonical EMITTER_KIND_* values "
        f"({sorted(EMITTER_KINDS)}); the legacy literal 'user' is forbidden. "
        f"Offenders: {offenders}"
    )


def test_agent_operation_writers_use_blessed_agent_emitters() -> None:
    missing_emitter: list[str] = []
    unblessed_emitter: list[str] = []
    dropped_context: list[str] = []
    for rel, node in _scan_calls():
        if not rel.startswith(_AGENT_TREE):
            continue
        if _call_name(node) not in _OPERATION_WRITERS:
            continue
        emitter = _kw(node, "emitter")
        if emitter is None:
            missing_emitter.append(f"{rel}:{node.lineno}")
            continue
        if not (
            isinstance(emitter, ast.Call)
            and _call_name(emitter) == _BLESSED_AGENT_EMITTER_CONSTRUCTOR
        ):
            unblessed_emitter.append(f"{rel}:{node.lineno}")
            continue
        context_arg = emitter.args[0] if emitter.args else None
        if isinstance(context_arg, ast.Constant) and context_arg.value is None:
            dropped_context.append(f"{rel}:{node.lineno}")
    assert not missing_emitter, (
        "Agent code may not rely on actor-id emitter inference (it records the write "
        "as user_direct). Pass emitter=emitter_from_invocation(...). "
        f"Missing: {missing_emitter}"
    )
    assert not unblessed_emitter, (
        "Agent operation writes must build their envelope via emitter_from_invocation "
        f"so the agent identity cannot be forged ad hoc. Offenders: {unblessed_emitter}"
    )
    assert not dropped_context, (
        "Tools always carry _invocation_context (set by the agent loop); passing a "
        "literal None discards model/conversation attribution from the operation row. "
        f"Offenders: {dropped_context}"
    )


def test_agent_operation_writers_only_assert_ai_created() -> None:
    offenders: list[str] = []
    for rel, node in _scan_calls():
        if not rel.startswith(_AGENT_TREE):
            continue
        if _call_name(node) not in _OPERATION_WRITERS:
            continue
        origin = _kw(node, "origin_class")
        if origin is None:
            continue
        if not _names_constant_or_name(
            origin, constant="ai_created", name="ORIGIN_AI_CREATED"
        ):
            offenders.append(f"{rel}:{node.lineno}")
    assert not offenders, (
        "Agent code may only assert origin_class=ai_created (or omit it and let the "
        f"gateway derive it from the agent emitter). Offenders: {offenders}"
    )


def test_legacy_unattributed_is_confined_to_version_restores() -> None:
    offenders: list[str] = []
    for rel, node in _scan_calls():
        origin = _kw(node, "origin_class")
        if origin is None:
            continue
        if _names_constant_or_name(
            origin, constant="legacy_unattributed", name="ORIGIN_LEGACY_UNATTRIBUTED"
        ) and not rel.startswith(_LEGACY_UNATTRIBUTED_ALLOWED_TREES):
            offenders.append(f"{rel}:{node.lineno}")
    assert not offenders, (
        "legacy_unattributed marks restored content whose original attribution was "
        "lost; only version-restore paths may assert it. New producers must record "
        f"a real origin class. Offenders: {offenders}"
    )


def test_gateway_pairs_are_pinned() -> None:
    assert ALLOWED_ORIGIN_CLASSES_BY_EMITTER_KIND == {
        "agent": frozenset({"ai_created"}),
        "user_direct": frozenset({"human_authored", "legacy_unattributed"}),
        "system": frozenset(
            {
                "human_authored",
                "deterministic_system",
                "connector_imported",
                "legacy_unattributed",
            }
        ),
    }, (
        "The origin-class pairs table is the AI boundary of the reliability metric. "
        "Changing it is a product decision: update this pin, the DB CHECK migration, "
        "and the provenance scan buckets together."
    )
    assert DEFAULT_ORIGIN_CLASS_BY_EMITTER_KIND == {
        "agent": "ai_created",
        "user_direct": "human_authored",
    }, "System emitters must keep declaring origin explicitly; no silent default."


def _pairs_from_check_sql(sql: str) -> dict[str, frozenset[str]]:
    """Parse {emitter_kind: allowed origin classes} back out of the CHECK SQL."""

    pairs: dict[str, frozenset[str]] = {}
    for kind, single in re.findall(
        r"emitter_kind = '(\w+)'\s+AND origin_class = '(\w+)'", sql
    ):
        pairs[kind] = frozenset({single})
    for kind, group in re.findall(
        r"emitter_kind = '(\w+)'\s+AND origin_class IN \(([^)]+)\)", sql
    ):
        pairs[kind] = frozenset(re.findall(r"'(\w+)'", group))
    return pairs


def test_db_check_constraint_mirrors_gateway_pairs() -> None:
    sql = _MIGRATION.read_text()
    assert _pairs_from_check_sql(sql) == dict(ALLOWED_ORIGIN_CLASSES_BY_EMITTER_KIND), (
        "The DB CHECK in migration 0316 must encode exactly the gateway pairs table. "
        "If the pairs change, ship a NEW migration (applied revisions are immutable) "
        "and update the pin in test_gateway_pairs_are_pinned."
    )
