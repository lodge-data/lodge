#!/usr/bin/env python3
"""Static alembic migration chain linter.

Parses every ``backend/migrations/versions/*.py`` file and verifies
the revision DAG is healthy BEFORE a PR merges:

- Every ``revision`` ID is unique across files.
- Every ``down_revision`` points at a known revision (or is None for
  the initial migration).
- The chain has exactly one head (revision no other migration claims
  as its ``down_revision``).
- The chain has exactly one root (the migration whose ``down_revision``
  is ``None``).

The goal is to catch the class of collision where two PRs each pick
the same next revision ID (e.g. two "0037"s) and both merge. Alembic
then refuses to upgrade at all because it cannot pick a head, which
breaks every deploy that runs ``alembic upgrade head`` on boot.

We have hit this three times (0032, 0037, 0433). Hosted GitHub CI does
run this parser, but the repo treats hosted CI as advisory (AGENTS.md,
Quality Bar), which is how 0433 merged anyway. The gates that actually
hold are local: ``make lint-backend-local`` runs it on every backend
change, and ``scripts/agent-test-plan.py`` emits it for any diff
touching ``backend/migrations/versions/``.

Pure Python, no alembic runtime or database required — wheel-less and
fast enough to run in sub-second on the full tree.

Exit code 0 on success, 1 on any structural problem.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

VERSIONS_DIR = Path(__file__).resolve().parent.parent / "backend" / "migrations" / "versions"

REVISION_RE = re.compile(r"""^revision\s*(?::\s*[^=]+)?=\s*['"]([^'"]+)['"]""", re.M)
DOWN_REVISION_RE = re.compile(
    r"""^down_revision\s*(?::\s*[^=]+)?=\s*(?:['"]([^'"]+)['"]|None)""",
    re.M,
)


def parse_migration(path: Path) -> tuple[str, str | None]:
    """Return (revision, down_revision) parsed from a migration file.

    Raises ValueError if either field is missing or the file isn't a
    well-formed alembic migration.
    """
    text = path.read_text(encoding="utf-8")

    rev_match = REVISION_RE.search(text)
    if not rev_match:
        raise ValueError(f"{path.name}: no 'revision = \"...\"' line found")

    down_match = DOWN_REVISION_RE.search(text)
    if not down_match:
        raise ValueError(
            f"{path.name}: no 'down_revision = \"...\"' or 'down_revision = None' line found"
        )

    revision = rev_match.group(1)
    down_revision = down_match.group(1)
    return revision, down_revision


def main() -> int:
    if not VERSIONS_DIR.is_dir():
        print(f"error: migrations directory not found: {VERSIONS_DIR}")
        return 1

    files = sorted(VERSIONS_DIR.glob("*.py"))
    if not files:
        print(f"error: no migrations found in {VERSIONS_DIR}")
        return 1

    parsed: list[tuple[Path, str, str | None]] = []
    errors: list[str] = []

    for path in files:
        if path.name == "__init__.py":
            continue
        try:
            revision, down_revision = parse_migration(path)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        parsed.append((path, revision, down_revision))

    by_revision: dict[str, list[Path]] = {}
    for path, revision, _ in parsed:
        by_revision.setdefault(revision, []).append(path)

    for revision, paths in by_revision.items():
        if len(paths) > 1:
            names = ", ".join(sorted(p.name for p in paths))
            errors.append(f"duplicate revision id '{revision}' used by {len(paths)} files: {names}")

    for path, _, down_revision in parsed:
        if down_revision is None:
            continue
        if down_revision not in by_revision:
            errors.append(
                f"{path.name}: down_revision '{down_revision}' does not match any "
                f"migration in {VERSIONS_DIR.name}/"
            )

    parents: set[str] = {down for _, _, down in parsed if down is not None}
    heads = [rev for rev in by_revision if rev not in parents]
    if len(heads) > 1:
        errors.append(
            f"migration chain has {len(heads)} heads, expected 1: "
            f"{', '.join(sorted(heads))}. "
            f"Two PRs likely picked the same next revision id and both merged. "
            f"Rename one migration to an '<n>a' suffix and repoint its successor."
        )

    roots = [rev for _, rev, down in parsed if down is None]
    if len(roots) > 1:
        errors.append(
            f"migration chain has {len(roots)} roots, expected 1: {', '.join(sorted(roots))}"
        )

    if errors:
        print("Migration chain problems:\n")
        for err in errors:
            print(f"  - {err}")
        print()
        return 1

    head = heads[0] if heads else "(none)"
    print(f"ok: {len(parsed)} migrations, 1 head ({head})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
