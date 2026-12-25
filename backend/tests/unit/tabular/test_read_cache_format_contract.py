"""A deploy keeps the read cache only if no response-shaping code changed under it.

Stored responses carry ``READ_CACHE_FORMAT_VERSION`` in their identity, not the
deployed build. These tests fail when the code that computes or serializes the
cached responses no longer matches the hash recorded for the current version, so
a change that could alter response bytes cannot ship while old bytes stay
reachable.
"""

from __future__ import annotations

import pytest

from backend.modules.ontology.read_cache import format_contract
from backend.modules.ontology.read_cache.format_version import READ_CACHE_FORMAT_VERSION
from backend.modules.ontology.read_cache.identity import request_identity

pytestmark = pytest.mark.unit


def _identity(version: int, monkeypatch: pytest.MonkeyPatch) -> str:
    import uuid

    from backend.modules.ontology.read_cache import identity

    monkeypatch.setattr(identity, "READ_CACHE_FORMAT_VERSION", version)
    return request_identity(
        surface="s",
        project_id=uuid.UUID(int=1),
        tenant_id=None,
        branch_id=None,
        capability_class=(),
        spec={},
    )


def test_the_response_shaping_code_matches_the_hash_recorded_for_this_version() -> None:
    latest = format_contract.load()["history"][-1]

    assert latest["version"] == READ_CACHE_FORMAT_VERSION, (
        "READ_CACHE_FORMAT_VERSION changed without recording the code hash. Run: "
        "python -m backend.modules.ontology.read_cache.format_contract record '<why>'"
    )
    assert latest["sources_sha256"] == format_contract.sources_hash(), (
        "Code that computes or serializes a cached entity page or cohort summary changed. "
        "If it can change response bytes, bump READ_CACHE_FORMAT_VERSION in "
        "backend/modules/ontology/read_cache/format_version.py. Either way, record the new "
        "hash with a one-line justification: python -m "
        "backend.modules.ontology.read_cache.format_contract record '<why>'"
    )


def test_every_recorded_change_has_a_justification_and_versions_never_go_back() -> None:
    history = format_contract.load()["history"]

    assert history, "the contract has no recorded version"
    assert all(entry["justification"].strip() for entry in history)
    versions = [entry["version"] for entry in history]
    assert versions == sorted(versions)


def test_every_hashed_module_exists() -> None:
    missing = [
        relative
        for relative in format_contract.SOURCES
        if not (format_contract._BACKEND / relative).is_file()
    ]

    assert not missing, f"format_contract.SOURCES names files that do not exist: {missing}"


def test_the_hash_changes_when_a_hashed_file_changes(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for relative in format_contract.SOURCES:
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((format_contract._BACKEND / relative).read_bytes())
    monkeypatch.setattr(format_contract, "_BACKEND", tmp_path)
    before = format_contract.sources_hash()

    (tmp_path / format_contract.SOURCES[0]).write_bytes(b"# changed\n")

    assert format_contract.sources_hash() != before


def test_line_ending_differences_do_not_change_the_hash(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for relative in format_contract.SOURCES:
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((format_contract._BACKEND / relative).read_bytes())
    monkeypatch.setattr(format_contract, "_BACKEND", tmp_path)
    before = format_contract.sources_hash()

    first = tmp_path / format_contract.SOURCES[0]
    first.write_bytes(first.read_bytes().replace(b"\n", b"\r\n"))

    assert format_contract.sources_hash() == before


def test_recording_requires_a_justification(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(format_contract, "CONTRACT_PATH", tmp_path / "contract.json")

    with pytest.raises(ValueError):
        format_contract.record("   ")


def test_the_format_version_is_part_of_the_identity_and_the_build_is_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.config import settings

    first = _identity(1, monkeypatch)
    monkeypatch.setattr(settings, "git_sha", "a-different-build", raising=False)

    assert _identity(1, monkeypatch) == first
    assert _identity(2, monkeypatch) != first
