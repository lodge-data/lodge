"""Compatibility-facade tests for the GitHub connector split."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import backend.core.connectors.sources.github.source as github_source_module
from backend.core.connectors.sources import github as github_module
from backend.core.connectors.sources.github import (
    GitHubConfigError,
    GitHubRepoIssuesStream,
    GitHubSource,
)

pytestmark = pytest.mark.unit


def _config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"repos": ["owner/repo"]}
    base.update(overrides)
    return base


def test_github_facade_exports_registered_source_identity() -> None:
    assert github_module.GitHubSource is GitHubSource
    assert github_module.GitHubRepoIssuesStream is GitHubRepoIssuesStream
    assert github_module.GitHubConfigError is GitHubConfigError
    assert github_module._GITHUB_BASE == "https://api.github.com"
    assert github_module._stringify(" value ") == "value"


def test_finalize_sync_materializes_and_clears_accumulator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_commit_tabular_table(**kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {"rows": 1, "mode": "upsert"}

    monkeypatch.setattr(github_source_module, "commit_tabular_table", fake_commit_tabular_table)
    source = GitHubSource(
        credentials={"personal_access_token": "t"},
        config=_config(output_table_name="issues_out"),
    )
    source._accumulator.append({"repo": "owner/repo", "number": 1})

    result = source.finalize_sync(
        session_factory=lambda: None,
        connector=SimpleNamespace(id="connector-1"),
        processed_document_ids=[],
    )

    assert result == {"github": {"tables": [{"rows": 1, "mode": "upsert"}]}}
    assert source._accumulator == []
    assert captured["display_name"] == "issues_out"
    assert captured["source_path"] == "github:issues_out"
    assert captured["key_columns"] == ["repo", "number"]
