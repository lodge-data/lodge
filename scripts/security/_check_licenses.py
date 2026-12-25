"""License-allowlist checker invoked by scripts/security-scan.sh.

Lives as a separate Python file (rather than inline in the bash
wrapper) because shell-quoting JSON + a regex allowlist is the
kind of thing that produces silent false positives — easier to
read + test as a Python module.

Usage:
    python scripts/security/_check_licenses.py --allowlist <path>

Exit codes:
    0 — every installed Python package's license is on the allowlist.
    1 — at least one violation. Names + licenses printed to stdout.
    2 — internal failure (pip-licenses missing, JSON parse error).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def load_allowlist(path: Path) -> set[str]:
    """Read the allowlist file. Strips leading/trailing whitespace,
    skips blank lines and lines starting with ``#``."""
    if not path.exists():
        print(f"allowlist not found: {path}", file=sys.stderr)
        sys.exit(2)
    allowed: set[str] = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        allowed.add(line)
    return allowed


def load_exceptions(path: Path | None) -> set[str]:
    """Read per-package exceptions. Returns the set of package
    names that have been compliance-reviewed and approved despite
    broken / unparseable license metadata. The file format is
    ``<package_name>\\t<reviewed_license_string>`` — only the
    package name is used for matching; the license string is the
    audit trail.

    Missing path → empty set (no exceptions, every UNKNOWN fails).
    """
    if path is None or not path.exists():
        return set()
    names: set[str] = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # Tab-separated; first column is package name.
        name = line.split("\t", 1)[0].strip()
        if name:
            names.add(name.lower())
    return names


def fetch_installed_packages() -> list[dict]:
    """Run ``pip-licenses --format=json`` and parse the result.

    pip-licenses is the canonical source for installed-package
    license metadata; its JSON output is one entry per package
    with at minimum ``Name`` and ``License`` keys.
    """
    proc = subprocess.run(
        [sys.executable, "-m", "piplicenses", "--format=json"],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        print(
            f"pip-licenses failed (rc={proc.returncode}): {proc.stderr[:200]}",
            file=sys.stderr,
        )
        sys.exit(2)
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        print(f"could not parse pip-licenses output: {exc}", file=sys.stderr)
        sys.exit(2)


def _normalize_license(value: str) -> str:
    """Strip the multi-line license-text payload some packages
    cram into the metadata ``License`` field. PyPI metadata
    technically allows the entire LICENSE file to land here;
    pip-licenses reports it verbatim. We only care about the
    canonical identifier on the first line."""
    return value.split("\n", 1)[0].strip()


def find_violations(
    packages: list[dict],
    allowlist: set[str],
    exceptions: set[str],
) -> list[tuple[str, str]]:
    """Return ``(package_name, license)`` for every package whose
    license is NOT on the allowlist. License values that contain
    multiple license names separated by ``;`` (some packages do
    that for dual-license dispositions) pass iff EVERY component
    is allowed — refusing to ship a dual-license dep where one
    side is a no-go (e.g. ``MIT; GPL-3.0``).

    Packages whose lowercased name appears in ``exceptions`` are
    skipped entirely — that file documents the compliance review
    that justifies bypassing the metadata-derived check.
    """
    bad: list[tuple[str, str]] = []
    for pkg in packages:
        name = pkg.get("Name", "?")
        if name.lower() in exceptions:
            continue
        license_field = _normalize_license(pkg.get("License") or "")
        if not license_field or license_field == "UNKNOWN":
            # An unknown license is treated as a violation —
            # operators must investigate before shipping. Add the
            # package to scripts/security/license-exceptions.txt after
            # confirming the upstream license out-of-band.
            bad.append((name, license_field or "(no license metadata)"))
            continue
        # Verbatim match: some packages report a fixed multi-
        # license string (e.g. ``"License A; License B; License C"``)
        # that's been compliance-reviewed and added to the
        # allowlist as a single entry. Accept the whole-field match
        # first so operators can pin "this exact verbatim string
        # is acceptable" without having to add every component
        # separately (which would over-permit single-license deps).
        if license_field in allowlist:
            continue
        # Otherwise, try splitting on ``;`` as the dual-license
        # convention. Pass iff EVERY component is allowlisted —
        # refusing to ship if any side is a no-go.
        components = [c.strip() for c in license_field.split(";") if c.strip()]
        if not all(c in allowlist for c in components):
            bad.append((name, license_field))
    return bad


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--allowlist", required=True, type=Path,
        help="path to the allowlist file (one canonical license per line)",
    )
    parser.add_argument(
        "--exceptions", default=None, type=Path,
        help=(
            "optional per-package exceptions file "
            "(<pkg><TAB><reviewed_license>). Packages listed here "
            "are skipped — the file IS the compliance audit trail."
        ),
    )
    args = parser.parse_args()

    allowlist = load_allowlist(args.allowlist)
    exceptions = load_exceptions(args.exceptions)
    packages = fetch_installed_packages()
    violations = find_violations(packages, allowlist, exceptions)

    if not violations:
        return 0

    print("Disallowed licenses found:")
    for name, lic in sorted(violations):
        print(f"    {name}\t{lic}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
