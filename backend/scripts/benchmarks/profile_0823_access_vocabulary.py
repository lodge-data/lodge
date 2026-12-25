"""Profile migrations 0828 and 0829 (tenant access vocabulary) against any database.

The migration renames and re-constrains vocabulary rows, so its cost is in how
long it holds locks on busy tables, not in how many rows it touches. This script
upgrades a database from revision 0827 through the additive revision 0828 to the
activation revision 0829 and reports, per phase, the wall
time and every relation lock the migration session held, with the longest time it
held each lock mode on each relation. Locks are sampled every few milliseconds
from a second connection, so a lock shorter than the interval can be missed.

Against a copy of production::

    python backend/scripts/benchmarks/profile_0823_access_vocabulary.py \
        --database-url postgresql+psycopg2://owner@host/lodge_copy

On a disposable local database it can first load synthetic data at scale::

    python backend/scripts/benchmarks/profile_0823_access_vocabulary.py \
        --database-url postgresql+psycopg2://me@127.0.0.1/lodge_profile \
        --seed --projects 20 --dimensions 200 --records 2000000 --principals 50000

The database must be at revision 0827, the revision before the additive one.
``--seed`` refuses a database that already has projects.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

os.environ.setdefault("PGAPPNAME", "profile_0823")
os.environ.setdefault("LODGE_SECRET_KEY", "profile-0823-" + uuid.uuid4().hex + uuid.uuid4().hex)
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import sqlalchemy as sa  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402

SAMPLE_SECONDS = 0.005
APPLICATION = "profile_0823"


@dataclass
class Span:
    first: float
    last: float


@dataclass
class Profile:
    phases: list[tuple[str, float, float]] = field(default_factory=list)
    current: str = "setup"
    samples: dict[tuple[str, str, str, bool], list[Span]] = field(
        default_factory=lambda: defaultdict(list)
    )


def _engine(url: str) -> sa.Engine:
    return sa.create_engine(url, connect_args={"options": "-c timezone=UTC"})


def _count(engine: sa.Engine, table: str) -> int:
    with engine.connect() as connection:
        return int(connection.scalar(sa.text(f"SELECT count(*) FROM {table}")) or 0)


def seed(engine: sa.Engine, projects: int, dimensions: int, records: int, principals: int) -> dict:
    """Load a synthetic tenant at scale with set-based statements (superuser only)."""
    with engine.begin() as connection:
        if connection.scalar(sa.text("SELECT count(*) FROM projects")):
            raise SystemExit("--seed needs an empty database: it already has projects")
        connection.execute(sa.text("SET session_replication_role = replica"))
        tenant, owner = uuid.uuid4(), uuid.uuid4()
        connection.execute(
            sa.text(
                "INSERT INTO users(id, tenant_id, email, display_name, created_at, updated_at, "
                "force_password_change) VALUES (:u, :t, 'owner@example.test', 'Owner', now(), "
                "now(), false)"
            ),
            {"u": owner, "t": tenant},
        )
        connection.execute(
            sa.text(
                "INSERT INTO projects(id, name, owner_id, created_at, updated_at, tenant_id) "
                "SELECT gen_random_uuid(), 'Profile project ' || n, :o, now(), now(), :t "
                "FROM generate_series(1, :n) n"
            ),
            {"o": owner, "t": tenant, "n": projects},
        )
        connection.execute(
            sa.text(
                "CREATE TEMP TABLE profile_projects AS SELECT id, row_number() OVER (ORDER BY id) "
                "AS n FROM projects"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO access_dimensions(id, tenant_id, project_id, kind, key, name) "
                "SELECT gen_random_uuid(), :t, p.id, CASE WHEN d % 4 = 0 THEN 'marking' "
                "ELSE 'scope' END, 'dimension_' || d, 'Dimension ' || d "
                "FROM profile_projects p, generate_series(1, :per) d"
            ),
            {"t": tenant, "per": max(1, dimensions // projects)},
        )
        connection.execute(
            sa.text(
                "INSERT INTO access_keys(id, tenant_id, project_id, dimension_id, value, name) "
                "SELECT gen_random_uuid(), :t, d.project_id, d.id, 'key' || k, 'Key ' || k "
                "FROM access_dimensions d, generate_series(1, 20) k"
            ),
            {"t": tenant},
        )
        tuples = max(1000, projects * 250)
        connection.execute(
            sa.text(
                "INSERT INTO access_tuples(id, tenant_id, project_id, scope_requirements, "
                "markings, fingerprint) "
                "SELECT gen_random_uuid(), :t, k.project_id, "
                "CASE WHEN d.kind = 'scope' THEN jsonb_build_array(jsonb_build_object("
                "'dimension_id', d.id, 'acceptable_keys', jsonb_build_array(k.id))) "
                "ELSE '[]'::jsonb END, "
                "CASE WHEN d.kind = 'marking' THEN ARRAY[k.id] ELSE '{}'::uuid[] END, "
                "md5(k.id::text) FROM (SELECT k.*, row_number() OVER () AS rn FROM "
                "access_keys k) k JOIN access_dimensions d ON d.id = k.dimension_id "
                "WHERE k.rn <= :tuples"
            ),
            {"t": tenant, "tuples": tuples},
        )
        connection.execute(
            sa.text(
                "CREATE TEMP TABLE profile_keys AS SELECT id, project_id, "
                "row_number() OVER (ORDER BY id) AS n FROM access_keys"
            )
        )
        connection.execute(
            sa.text(
                "CREATE TEMP TABLE profile_tuples AS SELECT id, project_id, "
                "row_number() OVER (ORDER BY id) AS n FROM access_tuples"
            )
        )
        keys = int(connection.scalar(sa.text("SELECT count(*) FROM profile_keys")) or 1)
        tuples = int(connection.scalar(sa.text("SELECT count(*) FROM profile_tuples")) or 1)
        connection.execute(
            sa.text(
                "INSERT INTO access_principal_grants(tenant_id, project_id, principal_kind, "
                "principal_id, key_id, source_kind, source_id) "
                "SELECT :t, k.project_id, 'user', 'principal-' || p, k.id, 'direct', "
                "gen_random_uuid() FROM generate_series(1, :principals) p "
                "CROSS JOIN generate_series(0, 3) j JOIN profile_keys k "
                "ON k.n = ((p::bigint * 7919 + j * 131) % :keys) + 1"
            ),
            {"t": tenant, "principals": principals, "keys": keys},
        )
        connection.execute(
            sa.text(
                "INSERT INTO principal_visible_tuples(tenant_id, project_id, principal_kind, "
                "principal_id, tuple_id) "
                "SELECT :t, x.project_id, 'user', 'principal-' || p, x.id "
                "FROM generate_series(1, :principals) p CROSS JOIN generate_series(0, 39) j "
                "JOIN profile_tuples x ON x.n = ((p::bigint * 104729 + j * 17) % :tuples) + 1"
            ),
            {"t": tenant, "principals": principals, "tuples": tuples},
        )
        connection.execute(
            sa.text(
                "INSERT INTO documents(id, project_id, tenant_id, title, source_path, created_at, "
                "updated_at, access_tuple_id, own_access_tuple_id) "
                "SELECT gen_random_uuid(), t.project_id, :t, 'Record', 'record.txt', now(), now(), "
                "t.id, t.id FROM generate_series(1, :records) r "
                "JOIN profile_tuples t ON t.n = (r::bigint * 7919 % :tuples) + 1"
            ),
            {"t": tenant, "records": records, "tuples": tuples},
        )
        connection.execute(
            sa.text(
                "INSERT INTO access_requirement_contributions(project_id, tenant_id, target_kind, "
                "target_id, source_kind, source_id, tuple_id) "
                "SELECT d.project_id, :t, 'document', d.id, 'direct', d.id, d.access_tuple_id "
                "FROM documents d WHERE d.access_tuple_id IS NOT NULL"
            ),
            {"t": tenant},
        )
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        for table in (
            "access_dimensions",
            "access_keys",
            "access_tuples",
            "access_principal_grants",
            "principal_visible_tuples",
            "documents",
            "access_requirement_contributions",
        ):
            connection.execute(sa.text(f"ANALYZE {table}"))
    return {
        table: _count(engine, table)
        for table in (
            "projects",
            "access_dimensions",
            "access_keys",
            "access_tuples",
            "access_principal_grants",
            "principal_visible_tuples",
            "documents",
            "access_requirement_contributions",
        )
    }


def _sample(url: str, profile: Profile, stop: threading.Event) -> None:
    engine = sa.create_engine(url, isolation_level="AUTOCOMMIT")
    query = sa.text(
        "SELECT coalesce(c.relname, l.locktype), l.mode, l.granted FROM pg_locks l "
        "JOIN pg_stat_activity a ON a.pid = l.pid LEFT JOIN pg_class c ON c.oid = l.relation "
        "WHERE a.application_name = :app AND a.pid <> pg_backend_pid() "
        "AND l.locktype IN ('relation', 'extend') AND c.relname NOT LIKE 'pg\\_%' "
        "AND c.relnamespace NOT IN (SELECT oid FROM pg_namespace WHERE nspname IN "
        "('pg_catalog', 'information_schema'))"
    )
    with engine.connect() as connection:
        while not stop.is_set():
            now = time.monotonic()
            seen = set()
            for relation, mode, granted in connection.execute(query, {"app": APPLICATION}):
                seen.add((profile.current, relation, mode, bool(granted)))
            for key in seen:
                spans = profile.samples[key]
                if spans and now - spans[-1].last <= SAMPLE_SECONDS * 4:
                    spans[-1].last = now
                else:
                    spans.append(Span(now, now))
            time.sleep(SAMPLE_SECONDS)
    engine.dispose()


def migrate(url: str) -> Profile:
    from backend.migrations import tenant_access_vocabulary

    profile = Profile()
    stop = threading.Event()

    revision = ["0828"]

    class Phase:
        def __init__(self, name: str) -> None:
            self.name = f"{revision[0]} {name}"

        def __enter__(self) -> None:
            self.started = time.monotonic()
            profile.current = self.name

        def __exit__(self, *exc: object) -> None:
            profile.phases.append((self.name, self.started, time.monotonic()))
            profile.current = "between"

    tenant_access_vocabulary.PHASE = Phase  # type: ignore[assignment]
    sampler = threading.Thread(target=_sample, args=(url, profile, stop), daemon=True)
    sampler.start()
    os.environ["DATABASE_URL"] = url
    os.environ["LODGE_DATABASE_URL"] = url
    os.environ["LODGE_DATABASE_MIGRATION_URL"] = url
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[2] / "migrations")
    )
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    try:
        command.upgrade(config, "0828")
        revision[0] = "0829"
        command.upgrade(config, "0829")
    finally:
        stop.set()
        sampler.join(timeout=5)
    return profile


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[len(ordered) // 2]


def measure(engine: sa.Engine, repeats: int = 5) -> dict[str, float]:
    """Median seconds for one principal refresh, one grant change and one tuple intern.

    Each runs in a transaction that is rolled back, in a tenant whose projects all
    hold tuples, so the numbers are the cost a writer pays.
    """
    with engine.connect() as connection:
        # The synthetic seed names its principals; real data does not, so fall back to
        # the principal holding the most key grants (a refresh does the most work there).
        row = (
            connection.execute(
                sa.text(
                    "SELECT g.project_id, g.principal_id FROM access_principal_grants g "
                    "WHERE g.principal_id = 'principal-1' LIMIT 1"
                )
            ).first()
            or connection.execute(
                sa.text(
                    "SELECT g.project_id, g.principal_id FROM access_principal_grants g "
                    "WHERE g.principal_kind = 'user' AND g.key_id IS NOT NULL "
                    "GROUP BY g.project_id, g.principal_id ORDER BY count(*) DESC LIMIT 1"
                )
            ).first()
        )
        if row is None:
            raise SystemExit("no user holds a key grant, so there is nothing to measure")
        project, principal = row
        key = connection.scalar(
            sa.text(
                "SELECT id FROM access_keys WHERE project_id = :p AND id NOT IN ("
                "SELECT key_id FROM access_principal_grants WHERE principal_id = :u "
                "AND key_id IS NOT NULL) LIMIT 1"
            ),
            {"p": project, "u": principal},
        )
        pair = connection.execute(
            sa.text(
                "SELECT array_agg(k.id) FROM (SELECT k.id FROM access_keys k JOIN "
                "access_dimensions d ON d.id = k.dimension_id WHERE k.project_id = :p "
                "AND d.kind = 'marking' ORDER BY k.id LIMIT 2) k"
            ),
            {"p": project},
        ).scalar()
        connection.rollback()
    statements = {
        "refresh_one_principal": (
            "SELECT lodge_refresh_access_visibility(:p, 'user', :u)",
            {"p": project, "u": principal},
        ),
        "grant_change": (
            "INSERT INTO access_principal_grants(tenant_id, project_id, principal_kind, "
            "principal_id, key_id, source_kind, source_id) SELECT tenant_id, project_id, 'user', "
            ":u, id, 'direct', gen_random_uuid() FROM access_keys WHERE id = :k",
            {"u": principal, "k": key},
        ),
        "tuple_intern": (
            "SELECT lodge_intern_access_tuple(:p, '[]'::jsonb, CAST(:m AS uuid[]))",
            {"p": project, "m": [str(item) for item in pair or ()]},
        ),
    }
    result: dict[str, float] = {}
    for name, (statement, params) in statements.items():
        timings = []
        for _ in range(repeats):
            with engine.connect() as connection:
                started = time.perf_counter()
                connection.execute(sa.text(statement), params)
                timings.append(time.perf_counter() - started)
                connection.rollback()
        result[name] = round(_median(timings), 4)
    return result


def _shared_dimensions(connection: sa.Connection, count: int) -> list:
    """Dimensions of up to ``count`` projects of one tenant that can be combined.

    Picks the local name used by the most projects of one tenant, among dimensions of
    one kind and case rule, so real data works as well as the synthetic seed.
    """
    group = connection.execute(
        sa.text(
            "SELECT d.tenant_id, n.name, d.kind, d.case_sensitive FROM access_dimension_names n "
            "JOIN access_dimensions d ON d.id = n.dimension_id AND d.project_id = n.project_id "
            "WHERE d.tenant_id IS NOT NULL AND NOT d.key LIKE '%lodge\\_system' "
            "GROUP BY 1, 2, 3, 4 HAVING count(*) > 1 ORDER BY count(*) DESC, 2 LIMIT 1"
        )
    ).first()
    if group is None:
        raise SystemExit("no tenant has two projects naming a dimension alike, so nothing to unify")
    return [
        row[0]
        for row in connection.execute(
            sa.text(
                "SELECT d.id FROM access_dimension_names n JOIN access_dimensions d "
                "ON d.id = n.dimension_id AND d.project_id = n.project_id "
                "WHERE d.tenant_id = :t AND n.name = :n AND d.kind = :k "
                "AND d.case_sensitive = :c ORDER BY n.project_id LIMIT :count"
            ),
            {"t": group[0], "n": group[1], "k": group[2], "c": group[3], "count": count},
        )
    ]


def unify_benchmark(engine: sa.Engine, count: int) -> dict:
    """Unify the same-named dimension of up to ``count`` projects into one dimension.

    With every project that is the heaviest case: each project's tuples, grants and
    key rows for the dimension are rewritten. The transaction is rolled back.
    """
    with engine.connect() as connection:
        owner = connection.scalar(sa.text("SELECT id FROM users LIMIT 1"))
        dimensions = _shared_dimensions(connection, count)
        projects = [
            row[0]
            for row in connection.execute(
                sa.text(
                    "SELECT DISTINCT project_id FROM access_dimension_names "
                    "WHERE dimension_id = ANY(:d)"
                ),
                {"d": dimensions},
            )
        ]
        connection.execute(sa.text("SELECT set_config('lodge.principal_kind', 'user', true)"))
        connection.execute(
            sa.text("SELECT set_config('lodge.principal_id', :u, true)"), {"u": str(owner)}
        )
        for project in projects:
            connection.execute(
                sa.text(
                    "INSERT INTO lodge_private.access_admin_receipts(backend_pid, transaction_id, "
                    "principal_kind, actor_id, tenant_id, project_id, operation, target, "
                    "expires_at) SELECT pg_backend_pid(), pg_current_xact_id()::text, 'user', :u, "
                    "tenant_id, id, 'vocabulary.unify', :s, now() + interval '1 hour' "
                    "FROM projects WHERE id = :p"
                ),
                {"u": owner, "p": project, "s": str(dimensions[0])},
            )
        started = time.perf_counter()
        result = connection.execute(
            sa.text(
                "SELECT lodge_unify_access_dimensions(:s, CAST(:m AS uuid[]), 'profile_dimension', "
                "'Profile dimension')"
            ),
            {"s": dimensions[0], "m": [str(item) for item in dimensions[1:]]},
        ).scalar()
        elapsed = time.perf_counter() - started
        connection.rollback()
    return {
        "seconds": round(elapsed, 3),
        "merged_dimensions": len(dimensions) - 1,
        "counts": (result or {})["counts"],
    }


def report(profile: Profile, rows: dict, total: float) -> dict:
    phases = []
    for name, started, ended in profile.phases:
        locks: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0])
        for (phase, relation, mode, granted), spans in profile.samples.items():
            if phase != name or not granted:
                continue
            longest = max((s.last - s.first + SAMPLE_SECONDS) for s in spans)
            locks[(relation, mode)] = [longest, float(len(spans))]
        waits = [
            (relation, mode, max(s.last - s.first + SAMPLE_SECONDS for s in spans))
            for (phase, relation, mode, granted), spans in profile.samples.items()
            if phase == name and not granted
        ]
        phases.append(
            {
                "phase": name,
                "seconds": round(ended - started, 3),
                "locks": [
                    {
                        "relation": relation,
                        "mode": mode,
                        "longest_hold_seconds": round(hold, 3),
                        "holds": int(count),
                    }
                    for (relation, mode), (hold, count) in sorted(
                        locks.items(), key=lambda item: -item[1][0]
                    )
                ],
                "lock_waits": [
                    {"relation": r, "mode": m, "longest_wait_seconds": round(w, 3)}
                    for r, m, w in waits
                ],
            }
        )
    return {"total_seconds": round(total, 3), "rows": rows, "phases": phases}


def _print(result: dict) -> None:
    for key in ("writer_cost_seconds", "unify"):
        if key in result:
            print(f"{key}: {json.dumps(result[key])}")
    print(f"rows: {json.dumps(result['rows'])}")
    print(f"total: {result['total_seconds']}s")
    for phase in result["phases"]:
        print(f"\n{phase['phase']}: {phase['seconds']}s")
        strong = [
            lock
            for lock in phase["locks"]
            if lock["mode"]
            in {"AccessExclusiveLock", "ShareRowExclusiveLock", "ShareLock", "ExclusiveLock"}
        ]
        for lock in strong:
            print(
                f"  {lock['mode']:<24} {lock['relation']:<58} "
                f"longest {lock['longest_hold_seconds']}s ({lock['holds']}x)"
            )
        weaker = len(phase["locks"]) - len(strong)
        if weaker:
            print(f"  ({weaker} weaker relation locks held, none blocking writers)")
        for wait in phase["lock_waits"]:
            print(f"  WAITED {wait['mode']} on {wait['relation']}: {wait['longest_wait_seconds']}s")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--seed", action="store_true", help="load synthetic data first")
    parser.add_argument("--projects", type=int, default=20)
    parser.add_argument("--dimensions", type=int, default=200)
    parser.add_argument("--records", type=int, default=2_000_000)
    parser.add_argument("--principals", type=int, default=50_000)
    parser.add_argument("--measure", action="store_true", help="time writers before and after")
    parser.add_argument("--json", type=Path, help="write the report as JSON")
    args = parser.parse_args()
    engine = _engine(args.database_url)
    with engine.connect() as connection:
        revision = connection.scalar(sa.text("SELECT version_num FROM alembic_version"))
    if revision != "0827":
        raise SystemExit(f"the database is at revision {revision}; profile from 0827")
    rows = (
        seed(engine, args.projects, args.dimensions, args.records, args.principals)
        if args.seed
        else {
            table: _count(engine, table)
            for table in (
                "access_dimensions",
                "access_keys",
                "access_tuples",
                "access_principal_grants",
            )
        }
    )
    projects_total = args.projects
    before = measure(engine) if args.seed or args.measure else None
    engine.dispose()
    started = time.monotonic()
    profile = migrate(args.database_url)
    result = report(profile, rows, time.monotonic() - started)
    if before is not None:
        engine = _engine(args.database_url)
        result["writer_cost_seconds"] = {"before": before, "after": measure(engine)}
        result["unify"] = {
            f"{count}_projects": unify_benchmark(engine, count) for count in (2, 5, projects_total)
        }
        engine.dispose()
    _print(result)
    if args.json:
        args.json.write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
