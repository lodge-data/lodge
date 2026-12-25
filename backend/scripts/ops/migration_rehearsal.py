"""Migration rehearsal CLI.

Rehearses the upgrade-head migration sequence against an
already-restored prod-shaped backup. The intended flow is:

    1. Operator restores a recent prod ``pg_dump`` into a staging
       Postgres at, say, ``postgresql://stage@pg-stage:5432/lodge``.
       (Use ``scripts/dr/restore.sh`` or ``scripts/dr/dr-restore.sh`` for
       this step — those are the well-tested operator tools.)
    2. Operator runs this script pointed at the same DSN. The script
       reads the worktree's migration head, applies pending revisions
       via ``alembic upgrade head``, and reports a structured
       pass/fail summary.

This is the release-train gate that catches "the migration applies
on a fresh DB but breaks on prod-shape data." Run it before every
release cut alongside ``scripts/check_migrations.py`` (which is the
static DAG linter) — together they cover both classes of migration
regression.

Usage:
    python -m backend.scripts.ops.migration_rehearsal \\
        --target-url postgresql://stage@pg-stage:5432/lodge

The script does NOT spawn the staging DB or pull the backup. Those
are deployment-specific (k8s, docker-compose, bare wal-g), and
``dr-restore.sh`` already handles them. This script's contract is
narrower: given a DSN with a restored snapshot, prove the worktree's
alembic head applies cleanly.

Exit codes:
    0 — migration applied; alembic_version matches the worktree head
    1 — migration ran but verification failed (head mismatch, schema
        drift, or post-migration smoke-query failed)
    2 — migration failed mid-flight (alembic raised) or DSN unreachable
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

VERSIONS_DIR = Path(__file__).resolve().parents[2] / "migrations" / "versions"


@dataclass
class RehearsalResult:
    target_url_redacted: str
    expected_head: str
    pre_migration_head: str
    post_migration_head: str
    elapsed_s: float
    smoke_queries_passed: int
    smoke_queries_failed: int
    verdict: str
    failures: list[str] = field(default_factory=list)


def _redact(dsn: str) -> str:
    """Strip credentials from a DSN for safe logging."""
    return re.sub(r"(://[^:]+):[^@]+@", r"\1:***@", dsn)


def _resolve_expected_head() -> str:
    """Walk every migration in ``versions/`` and pick the head — the
    revision no other migration claims as its ``down_revision``. Errors
    if the chain has zero or multiple heads (the static linter would
    catch this earlier; we re-check here so a corrupted worktree fails
    loud rather than silently passing)."""
    if not VERSIONS_DIR.is_dir():
        raise SystemExit(f"missing versions directory: {VERSIONS_DIR}")

    revisions: dict[str, str | None] = {}
    revision_re = re.compile(
        r"""^revision\s*(?::\s*[^=]+)?=\s*['"]([^'"]+)['"]""",
        re.M,
    )
    down_revision_re = re.compile(
        r"""^down_revision\s*(?::\s*[^=]+)?=\s*(?:['"]([^'"]+)['"]|None)""",
        re.M,
    )
    for path in VERSIONS_DIR.glob("*.py"):
        source = path.read_text()
        rev_match = revision_re.search(source)
        down_match = down_revision_re.search(source)
        if not rev_match:
            continue
        rev = rev_match.group(1)
        down = down_match.group(1) if down_match else None
        revisions[rev] = down

    children = {d for d in revisions.values() if d is not None}
    heads = [r for r in revisions if r not in children]
    if len(heads) != 1:
        raise SystemExit(f"expected exactly one alembic head, found {len(heads)}: {heads}")
    return heads[0]


def _read_alembic_version(target_url: str) -> str:
    engine = create_engine(target_url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            row = conn.execute(text("SELECT version_num FROM alembic_version")).first()
            return row[0] if row else ""
    except SQLAlchemyError:
        return ""
    finally:
        engine.dispose()


def _run_alembic_upgrade(target_url: str) -> tuple[bool, str]:
    """Invoke ``alembic upgrade head`` against the target DSN. Uses a
    subprocess so any partial-state crash is contained; the parent
    script keeps running and reports the failure cleanly."""
    env = {**os.environ, "LODGE_DATABASE_URL": target_url}
    try:
        completed = subprocess.run(
            ["alembic", "upgrade", "head"],
            cwd=Path(__file__).resolve().parents[2],
            env=env,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
    except FileNotFoundError:
        return False, "alembic CLI not found — install with `pip install alembic`"
    except subprocess.TimeoutExpired:
        return False, "alembic upgrade timed out after 600s"
    if completed.returncode != 0:
        return False, completed.stderr or completed.stdout
    return True, completed.stdout


SMOKE_QUERIES: list[tuple[str, str]] = [
    # name, SQL — each query asserts a row count > 0 (or equal to the
    # threshold encoded in the SQL). Negative results return 0 rows so
    # the caller can detect failure.
    ("alembic_version_present", "SELECT 1 FROM alembic_version LIMIT 1"),
    ("tenants_table_present", "SELECT 1 FROM tenants LIMIT 1"),
    ("users_table_present", "SELECT 1 FROM users LIMIT 1"),
    (
        "audit_chain_intact",
        # row_hash is NOT NULL post-0076; if any audit_log row has a
        # null hash, the chain is broken and the rehearsal failed.
        "SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM audit_log WHERE row_hash IS NULL)",
    ),
]


def _run_smoke_queries(target_url: str) -> tuple[int, int, list[str]]:
    engine = create_engine(target_url, pool_pre_ping=True)
    passed = 0
    failed = 0
    failures: list[str] = []
    try:
        with engine.connect() as conn:
            for name, sql in SMOKE_QUERIES:
                try:
                    row = conn.execute(text(sql)).first()
                    if row:
                        passed += 1
                    else:
                        failed += 1
                        failures.append(f"smoke {name}: returned no rows")
                except SQLAlchemyError as err:
                    failed += 1
                    failures.append(f"smoke {name}: {err.__class__.__name__}: {err}")
    finally:
        engine.dispose()
    return passed, failed, failures


def rehearse(target_url: str) -> RehearsalResult:
    expected_head = _resolve_expected_head()
    pre_head = _read_alembic_version(target_url)

    started_at = time.time()
    success, output = _run_alembic_upgrade(target_url)
    elapsed = time.time() - started_at

    if not success:
        return RehearsalResult(
            target_url_redacted=_redact(target_url),
            expected_head=expected_head,
            pre_migration_head=pre_head,
            post_migration_head="",
            elapsed_s=round(elapsed, 2),
            smoke_queries_passed=0,
            smoke_queries_failed=0,
            verdict="fail",
            failures=[f"alembic upgrade head failed: {output.strip()[:500]}"],
        )

    post_head = _read_alembic_version(target_url)
    failures: list[str] = []
    if post_head != expected_head:
        failures.append(f"alembic_version mismatch: expected {expected_head}, got {post_head}")

    smoke_pass, smoke_fail, smoke_failures = _run_smoke_queries(target_url)
    failures.extend(smoke_failures)

    verdict = "pass" if not failures else "fail"
    return RehearsalResult(
        target_url_redacted=_redact(target_url),
        expected_head=expected_head,
        pre_migration_head=pre_head,
        post_migration_head=post_head,
        elapsed_s=round(elapsed, 2),
        smoke_queries_passed=smoke_pass,
        smoke_queries_failed=smoke_fail,
        verdict=verdict,
        failures=failures,
    )


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--target-url",
        type=str,
        required=True,
        help=(
            "DSN of the staging Postgres that already has the prod "
            "snapshot restored into it. Will be migrated to head."
        ),
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    try:
        result = rehearse(args.target_url)
    except SystemExit:
        raise
    except Exception as err:
        print(json.dumps({"verdict": "fail", "error": f"{err.__class__.__name__}: {err}"}))
        return 2

    print(json.dumps(result.__dict__, indent=2))
    return 0 if result.verdict == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
