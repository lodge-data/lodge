"""Unit tests for scripts/_check_licenses.py.

The script is invoked by scripts/security/security-scan.sh as the
license-allowlist gate. Coverage focuses on the splitter +
exception-list semantics — the parts most likely to silently
mis-classify a dep on a future version bump.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Importable as a sibling-module trick: the file is at scripts/security/_check_licenses.py
# at repo root. The conftest's pytest path doesn't include that, so
# we splice it in.
_REPO_ROOT = Path(__file__).resolve().parents[4]
_SCRIPTS_DIR = _REPO_ROOT / "scripts" / "security"
sys.path.insert(0, str(_SCRIPTS_DIR))

# ruff: noqa: E402 - intentionally after sys.path mutation.
import _check_licenses  # type: ignore[import-not-found]


def test_normalize_license_strips_multiline_text() -> None:
    """pip-licenses sometimes echoes the entire LICENSE file
    contents into the License metadata field. Only the first line
    (the canonical identifier) should be considered."""
    raw = "MIT License\n\nCopyright (c) 2024 Foo\n\nPermission is hereby granted..."
    assert _check_licenses._normalize_license(raw) == "MIT License"


def test_normalize_license_handles_empty() -> None:
    assert _check_licenses._normalize_license("") == ""
    assert _check_licenses._normalize_license("   ") == ""


def test_load_allowlist_skips_comments_and_blanks(tmp_path: Path) -> None:
    f = tmp_path / "allowed.txt"
    f.write_text("# header comment\nMIT\n\n  # indented comment\nApache-2.0\nBSD-3-Clause\n")
    allowed = _check_licenses.load_allowlist(f)
    assert allowed == {"MIT", "Apache-2.0", "BSD-3-Clause"}


def test_load_exceptions_returns_lowercased_names(
    tmp_path: Path,
) -> None:
    f = tmp_path / "exceptions.txt"
    f.write_text("# header\nloro\tMIT (verified upstream)\nSomePkg\tApache-2.0\n")
    exceptions = _check_licenses.load_exceptions(f)
    # Lowercased so case-insensitive package matching works.
    assert "loro" in exceptions
    assert "somepkg" in exceptions


def test_load_exceptions_missing_returns_empty(
    tmp_path: Path,
) -> None:
    assert _check_licenses.load_exceptions(None) == set()
    assert _check_licenses.load_exceptions(tmp_path / "missing.txt") == set()


def test_find_violations_clean_passes() -> None:
    pkgs = [{"Name": "foo", "License": "MIT"}]
    bad = _check_licenses.find_violations(pkgs, allowlist={"MIT"}, exceptions=set())
    assert bad == []


def test_find_violations_unknown_license_fails() -> None:
    """A package with UNKNOWN or empty license must NOT pass —
    operators must investigate and either fix the dep or add an
    exception entry."""
    pkgs = [
        {"Name": "broken-pkg", "License": "UNKNOWN"},
        {"Name": "no-license-pkg", "License": ""},
    ]
    bad = _check_licenses.find_violations(pkgs, allowlist={"MIT"}, exceptions=set())
    assert len(bad) == 2
    names = {n for n, _ in bad}
    assert names == {"broken-pkg", "no-license-pkg"}


def test_find_violations_exceptions_skip_unknown() -> None:
    """A package on the exceptions list passes even with UNKNOWN
    license metadata — that file IS the compliance audit trail."""
    pkgs = [{"Name": "loro", "License": "UNKNOWN"}]
    bad = _check_licenses.find_violations(pkgs, allowlist={"MIT"}, exceptions={"loro"})
    assert bad == []


def test_find_violations_exception_match_is_case_insensitive() -> None:
    """Package-name matching against the exceptions set is
    case-insensitive; pip-licenses sometimes capitalizes
    differently than PyPI."""
    pkgs = [{"Name": "Loro", "License": "UNKNOWN"}]
    bad = _check_licenses.find_violations(pkgs, allowlist=set(), exceptions={"loro"})
    assert bad == []


def test_find_violations_verbatim_match_passes() -> None:
    """A multi-license string that's added verbatim to the
    allowlist (e.g. ``"BSD License; GPL; Public Domain"``) passes
    as a whole-field match without splitting."""
    pkgs = [
        {
            "Name": "docutils",
            "License": "BSD License; GNU General Public License (GPL); Public Domain",
        }
    ]
    allow = {"BSD License; GNU General Public License (GPL); Public Domain"}
    bad = _check_licenses.find_violations(pkgs, allowlist=allow, exceptions=set())
    assert bad == []


def test_find_violations_split_components_must_all_pass() -> None:
    """Without a verbatim allowlist entry, the splitter falls
    back to per-component checking. If ANY component is not
    allowed, the package fails."""
    pkgs = [
        {"Name": "mixed", "License": "MIT; GPL-3.0"},
    ]
    bad = _check_licenses.find_violations(pkgs, allowlist={"MIT"}, exceptions=set())
    assert len(bad) == 1
    assert bad[0][0] == "mixed"


def test_find_violations_dual_license_both_allowed_passes() -> None:
    pkgs = [
        {"Name": "permissive-dual", "License": "MIT; BSD-3-Clause"},
    ]
    bad = _check_licenses.find_violations(
        pkgs,
        allowlist={"MIT", "BSD-3-Clause"},
        exceptions=set(),
    )
    assert bad == []


def test_find_violations_disallowed_single_fails() -> None:
    pkgs = [
        {"Name": "gpl-pkg", "License": "GPL-3.0-only"},
    ]
    bad = _check_licenses.find_violations(pkgs, allowlist={"MIT", "Apache-2.0"}, exceptions=set())
    assert len(bad) == 1
    assert bad[0] == ("gpl-pkg", "GPL-3.0-only")


def test_find_violations_missing_license_key_fails() -> None:
    """A package dict missing the License key entirely (a pip-
    licenses output shape change could produce this) must NOT
    silently pass — operator should investigate."""
    pkgs = [{"Name": "no-key-pkg"}]
    bad = _check_licenses.find_violations(pkgs, allowlist={"MIT"}, exceptions=set())
    assert len(bad) == 1
    assert bad[0][0] == "no-key-pkg"


def test_find_violations_multiline_license_takes_first_line() -> None:
    """End-to-end coverage: when a package's License field is the
    full LICENSE file text (multi-line), the checker should match
    against the canonical first-line identifier. Guards against an
    accidental removal of _normalize_license that would otherwise
    pass all 13 prior unit tests."""
    pkgs = [
        {
            "Name": "tiktoken-like",
            "License": (
                "MIT License\n\nCopyright (c) 2022 Foo\n\n"
                "Permission is hereby granted, free of charge, to any person..."
            ),
        }
    ]
    bad = _check_licenses.find_violations(
        pkgs,
        allowlist={"MIT License"},
        exceptions=set(),
    )
    assert bad == []
