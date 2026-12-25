"""Edge visibility follows each endpoint's live RLS with high-volume kinds checked inline.

``lodge_endpoint_access`` checks entity, datatable, pipeline,
ontology-operation, file, transform and connector endpoints with an inline
``EXISTS`` so their deny lists are computed once per statement instead of once
per row. Every other kind still goes through ``lodge_asset_endpoint_visible``.
"""

from __future__ import annotations

import uuid
from importlib import import_module

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.edges import AssetEdge
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.apps.test_lineage_endpoint_plans import endpoints as endpoints
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration

_INLINE = import_module(
    "backend.migrations.versions.0901_inline_source_endpoints"
).INLINE_ENDPOINT_TABLES


@pytest.fixture
def lineage(owner_engine, access_fixture, endpoints):
    """datatable -> entity and file -> datatable, both checked inline."""

    refs = dict(endpoints)
    edges = {
        "row": AssetEdge(
            tenant_id=access_fixture.tenant,
            upstream_kind="datatable",
            upstream_id=refs["datatable"],
            downstream_kind="entity",
            downstream_id=refs["entity"],
            edge_type="produces",
        ),
        "file": AssetEdge(
            tenant_id=access_fixture.tenant,
            upstream_kind="file",
            upstream_id=refs["file"],
            downstream_kind="datatable",
            downstream_id=refs["datatable"],
            edge_type="produces",
        ),
    }
    with Session(owner_engine) as session:
        session.add_all(edges.values())
        session.commit()
        ids = {name: edge.id for name, edge in edges.items()} | {"entity": refs["entity"]}
    try:
        yield ids
    finally:
        with Session(owner_engine) as session:
            session.execute(
                text("DELETE FROM asset_edges WHERE id = ANY(CAST(:ids AS uuid[]))"),
                {"ids": [ids["row"], ids["file"]]},
            )
            session.commit()


def _visible_edges(session: Session, ids: dict[str, uuid.UUID]) -> set[str]:
    found = set(
        session.scalars(
            text("SELECT id FROM asset_edges WHERE id = ANY(CAST(:ids AS uuid[]))"),
            {"ids": [ids["row"], ids["file"]]},
        )
    )
    return {name for name in ("row", "file") if ids[name] in found}


def test_edge_visibility_tracks_live_endpoint_access(engine, owner_engine, access_fixture, lineage):
    f = access_fixture
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert _visible_edges(session, lineage) == {"row", "file"}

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
                {"tuple": restricted, "id": lineage["entity"]},
            )
            owner.commit()
        session.rollback()
        assert _visible_edges(session, lineage) == {"file"}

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
        session.rollback()
        assert _visible_edges(session, lineage) == {"row", "file"}

        with principal_scope(AccessPrincipal("user", str(uuid.uuid4()))):
            session.rollback()
            # A stranger reads no project, so neither the file nor the
            # restricted record is an endpoint they may see.
            assert _visible_edges(session, lineage) == set()

        with tenant_scope(uuid.uuid4()):
            session.rollback()
            assert _visible_edges(session, lineage) == set()


def test_endpoint_policy_inlines_high_volume_kinds_only(owner_engine):
    with owner_engine.connect() as connection:
        read, write = connection.execute(
            text(
                "SELECT qual, with_check FROM pg_policies "
                "WHERE tablename = 'asset_edges' AND policyname = 'lodge_endpoint_access'"
            )
        ).one()
        function = " ".join(
            connection.scalar(
                text(
                    "SELECT pg_get_functiondef("
                    "'lodge_asset_endpoint_visible(text, uuid)'::regprocedure)"
                )
            ).split()
        )
    for kind, table in _INLINE.items():
        # The inline arm must check the same table the function resolves.
        assert (
            f"WHEN '{kind}' THEN RETURN EXISTS (SELECT 1 FROM public.{table} WHERE id = p_id);"
            in function
        )
    for predicate in (read, write):
        # Both endpoints check every inline kind's table and fall back to the
        # function for every other kind.
        for table in _INLINE.values():
            assert predicate.count(f"FROM {table} endpoint") == 2, table
        assert predicate.count("lodge_asset_endpoint_visible") == 2
