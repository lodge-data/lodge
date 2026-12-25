"""Cached endpoint plans keep live invoker visibility and graph semantics."""

from __future__ import annotations

import statistics
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable
from backend.modules.lineage.staleness import compute_staleness
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import access_fixture as access_fixture

_SQL = Path(__file__).parents[3] / "migrations" / "sql"


def _install(owner_engine, *, cached: bool) -> None:
    suffix = "" if cached else "_down"
    with owner_engine.begin() as connection:
        connection.execute(text((_SQL / f"0690c_lineage_endpoint_plans{suffix}.sql").read_text()))


def _visible(session, kind, identity):
    return session.scalar(
        text("SELECT lodge_asset_endpoint_visible(:kind, :id)"),
        {"kind": kind, "id": identity},
    )


@pytest.fixture
def endpoints(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        rows = [
            Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="Person",
                canonical_name="Input",
            ),
            FileAsset(
                project_id=f.project,
                tenant_id=f.tenant,
                name="Input file",
                filename="input.txt",
                content_type="text/plain",
                size_bytes=1,
                blob_key=f"probe/{uuid.uuid4()}",
            ),
            DataTable(
                project_id=f.project,
                tenant_id=f.tenant,
                display_name="Output",
                pg_table_name=f"probe_{uuid.uuid4().hex}",
            ),
        ]
        session.add_all(rows)
        session.flush()
        refs = list(zip(("entity", "file", "datatable"), [row.id for row in rows], strict=True))
        session.commit()
    return refs


def test_cached_endpoint_rechecks_current_floors_and_principal(
    engine, owner_engine, access_fixture, endpoints
):
    f = access_fixture
    kind, identity = endpoints[0]
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert all(_visible(session, *ref) for ref in endpoints)
        # Warm the same connection's cached statements before restrictions move.
        for _ in range(8):
            assert _visible(session, kind, identity)
        with Session(owner_engine) as owner:
            restricted = intern_requirements(
                owner,
                f.project,
                AccessRequirements(
                    frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})
                ),
            )
            owner.execute(
                text("UPDATE entities SET own_access_tuple_id=:tuple WHERE id=:id"),
                {"tuple": restricted, "id": identity},
            )
            owner.commit()
        assert not _visible(session, kind, identity)
        grant = uuid.uuid4()
        with Session(owner_engine) as owner:
            replace_principal_grants(
                owner,
                f.project,
                f.principal,
                source_kind="direct",
                source_id=grant,
                key_ids=[f.first],
            )
            owner.commit()
        assert _visible(session, kind, identity)
        with principal_scope(AccessPrincipal("user", str(uuid.uuid4()))):
            assert not _visible(session, kind, identity)
        assert _visible(session, kind, identity)
        with Session(owner_engine) as owner:
            replace_principal_grants(
                owner, f.project, f.principal, source_kind="direct", source_id=grant
            )
            owner.commit()
        assert not _visible(session, kind, identity)
        with tenant_scope(uuid.uuid4()):
            assert not any(_visible(session, *ref) for ref in endpoints)
        assert all(_visible(session, *ref) for ref in endpoints[1:])
        assert not _visible(session, "not_a_kind", endpoints[1][1])
        assert not _visible(session, None, endpoints[1][1])
        assert not _visible(session, "file", None)
        assert not _visible(session, "file", uuid.uuid4())


def test_mixed_graph_and_forward_downgrade_keep_exact_visible_result(
    engine, owner_engine, access_fixture, endpoints
):
    f = access_fixture
    now = datetime.now(timezone.utc)
    with Session(owner_engine) as owner:
        for index, (kind, identity) in enumerate(endpoints):
            owner.add(
                AssetMaterialization(
                    tenant_id=f.tenant,
                    asset_kind=kind,
                    asset_id=identity,
                    emitted_at=now - timedelta(hours=1 if index == 1 else 0),
                )
            )
        for source, target in zip(endpoints, endpoints[1:]):
            owner.add(
                AssetEdge(
                    tenant_id=f.tenant,
                    upstream_kind=source[0],
                    upstream_id=source[1],
                    downstream_kind=target[0],
                    downstream_id=target[1],
                    edge_type="produces",
                )
            )
        owner.commit()
    results = []
    try:
        for cached in (False, True, False, True):
            _install(owner_engine, cached=cached)
            with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
                results.append(compute_staleness(session, endpoints, tenant_id=f.tenant))
                assert all(_visible(session, *ref) for ref in endpoints)
                function = session.execute(
                    text(
                        "SELECT prosecdef, provolatile, proconfig FROM pg_proc "
                        "WHERE oid='lodge_asset_endpoint_visible(text,uuid)'::regprocedure"
                    )
                ).one()
                assert function[0] is False
                assert function[1] == "s"
                assert function[2] == ["search_path=pg_catalog, public, pg_temp"]
        assert all(result == results[0] for result in results)
        assert {str(value) for value in results[0].values()} == {
            "fresh",
            "stale",
            "upstream_pending",
        }
    finally:
        _install(owner_engine, cached=True)


def test_actual_shared_graph_cached_plan_comparison(engine, owner_engine, access_fixture, capsys):
    f = access_fixture
    files = [
        FileAsset(
            project_id=f.project,
            tenant_id=f.tenant,
            name=f"Input {index}",
            filename=f"input-{index}.txt",
            content_type="text/plain",
            size_bytes=1,
            blob_key=f"probe/{uuid.uuid4()}",
        )
        for index in range(64)
    ]
    tables = [
        DataTable(
            project_id=f.project,
            tenant_id=f.tenant,
            display_name=f"Output {index}",
            pg_table_name=f"probe_{uuid.uuid4().hex}",
        )
        for index in range(28)
    ]
    with Session(owner_engine) as owner:
        owner.add_all([*files, *tables])
        owner.flush()
        refs = [("datatable", table.id) for table in tables]
        now = datetime.now(timezone.utc)
        for row in files:
            owner.add(
                AssetMaterialization(
                    tenant_id=f.tenant, asset_kind="file", asset_id=row.id, emitted_at=now
                )
            )
        for table in tables:
            owner.add(
                AssetMaterialization(
                    tenant_id=f.tenant,
                    asset_kind="datatable",
                    asset_id=table.id,
                    emitted_at=now - timedelta(hours=1),
                )
            )
            for row in files:
                owner.add(
                    AssetEdge(
                        tenant_id=f.tenant,
                        upstream_kind="file",
                        upstream_id=row.id,
                        downstream_kind="datatable",
                        downstream_id=table.id,
                        edge_type="produces",
                    )
                )
        owner.commit()
    verdicts = []
    timings = {}
    try:
        for cached in (False, True):
            _install(owner_engine, cached=cached)
            elapsed = []
            with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
                for _ in range(3):
                    started = time.perf_counter()
                    verdicts.append(compute_staleness(session, refs, tenant_id=f.tenant))
                    elapsed.append(1000 * (time.perf_counter() - started))
            timings["cached" if cached else "dynamic"] = statistics.median(elapsed)
        assert all(value == verdicts[0] for value in verdicts)
        assert {str(value) for value in verdicts[0].values()} == {"stale"}
        with capsys.disabled():
            print(f"\nEndpoint plan comparison, 1792 mixed edges: {timings}")
    finally:
        _install(owner_engine, cached=True)
