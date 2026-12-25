from __future__ import annotations

from pathlib import Path


def test_policy_key_statistics_index_uses_a_btree_compatible_expression() -> None:
    source = (
        Path(__file__).resolve().parents[3]
        / "migrations"
        / "versions"
        / "0463_policy_carrier_project_index.py"
    ).read_text(encoding="utf-8")

    assert "ON entities (((properties -> '__lodge_policy__') IS NOT NULL))" in source
    assert "ON entities ((properties -> '__lodge_policy__'))" not in source
