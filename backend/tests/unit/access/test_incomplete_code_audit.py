from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "scripts" / "incomplete-code-audit.py"
SPEC = importlib.util.spec_from_file_location("incomplete_code_audit", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
AUDIT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AUDIT)


def test_actionable_markers_are_case_sensitive() -> None:
    assert AUDIT.contains_finding("# TODO: remove compatibility path")
    assert AUDIT.contains_finding("# FIXME: preserve the complete payload")
    assert not AUDIT.contains_finding('"All time": "Todo el tiempo"')
    assert not AUDIT.contains_finding('"All fields": "Todos los campos"')


def test_incomplete_phrases_remain_case_insensitive() -> None:
    assert AUDIT.contains_finding("This branch is NOT IMPLEMENTED yet")
    assert AUDIT.contains_finding("Future work will add cancellation")


def test_repository_has_no_unclassified_incomplete_code(capsys) -> None:
    assert AUDIT.main() == 0
    assert capsys.readouterr().out == "No shipped incomplete-code markers found.\n"
