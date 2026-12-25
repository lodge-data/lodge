"""Tests for compute_staleness."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets import AssetKind
from backend.modules.lineage import StalenessStatus, compute_staleness
from backend.modules.lineage.staleness import (
    MAX_LINEAGE_DEPTH,
    StalenessVerdict,
    compute_staleness_verdicts,
)
from backend.tests.unit.misc.staleness_helpers import _edge, _mat

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def lineage_endpoint_owner(db_session: Session, admin_user) -> None:
    db_session.info["staleness_owner_id"] = admin_user.id


class TestComputeStaleness:
    def test_no_refs_returns_empty(self, db_session: Session) -> None:
        assert compute_staleness(db_session, []) == {}

    def test_unknown_when_no_materialization(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def unexpected_walk(*args, **kwargs):
            pytest.fail("unknown assets must not read upstream lineage")

        monkeypatch.setattr("backend.modules.lineage.staleness._upstream_edges", unexpected_walk)
        asset_id = uuid.uuid4()
        result = compute_staleness(db_session, [(AssetKind.DOCUMENT.value, asset_id)])
        assert result[(AssetKind.DOCUMENT.value, asset_id)] == StalenessStatus.UNKNOWN

    def test_only_materialized_assets_seed_the_walk(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from backend.modules.lineage import staleness

        known = (AssetKind.DOCUMENT.value, uuid.uuid4())
        unknown = (AssetKind.DOCUMENT.value, uuid.uuid4())
        _mat(db_session, AssetKind.DOCUMENT, known[1], datetime.now(timezone.utc))
        db_session.flush()
        original = staleness._upstream_edges
        seeds = []

        def capture_walk(session, refs, **kwargs):
            seeds.extend(refs)
            return original(session, refs, **kwargs)

        monkeypatch.setattr(staleness, "_upstream_edges", capture_walk)
        result = compute_staleness(db_session, [known, unknown])

        assert seeds == [known]
        assert result == {known: StalenessStatus.FRESH, unknown: StalenessStatus.UNKNOWN}

    def test_fresh_when_no_upstream_edges(self, db_session: Session) -> None:
        """Asset with a materialization but no upstream edges is fresh
        — nothing could make it stale."""
        asset_id = uuid.uuid4()
        _mat(
            db_session,
            AssetKind.DOCUMENT,
            asset_id,
            datetime.now(timezone.utc),
        )
        db_session.flush()
        result = compute_staleness(db_session, [(AssetKind.DOCUMENT.value, asset_id)])
        assert result[(AssetKind.DOCUMENT.value, asset_id)] == StalenessStatus.FRESH

    def test_fresh_when_upstream_is_older(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        up = uuid.uuid4()
        down = uuid.uuid4()
        _mat(db_session, AssetKind.DOCUMENT, up, now - timedelta(hours=2))
        _mat(db_session, AssetKind.DATATABLE, down, now)
        _edge(
            db_session,
            (AssetKind.DOCUMENT, up),
            (AssetKind.DATATABLE, down),
        )
        db_session.flush()
        result = compute_staleness(db_session, [(AssetKind.DATATABLE.value, down)])
        assert result[(AssetKind.DATATABLE.value, down)] == StalenessStatus.FRESH

    def test_stale_when_upstream_is_newer(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        up = uuid.uuid4()
        down = uuid.uuid4()
        _mat(db_session, AssetKind.DATATABLE, down, now - timedelta(hours=2))
        _mat(db_session, AssetKind.DOCUMENT, up, now)
        _edge(
            db_session,
            (AssetKind.DOCUMENT, up),
            (AssetKind.DATATABLE, down),
        )
        db_session.flush()
        result = compute_staleness(db_session, [(AssetKind.DATATABLE.value, down)])
        assert result[(AssetKind.DATATABLE.value, down)] == StalenessStatus.STALE

    def test_upstream_without_materialization_is_ignored(self, db_session: Session) -> None:
        """An upstream with no materialization event can't be proven
        newer, so it shouldn't flip the downstream to stale."""
        now = datetime.now(timezone.utc)
        up = uuid.uuid4()
        down = uuid.uuid4()
        _mat(db_session, AssetKind.DATATABLE, down, now)
        _edge(
            db_session,
            (AssetKind.DOCUMENT, up),
            (AssetKind.DATATABLE, down),
        )
        db_session.flush()
        result = compute_staleness(db_session, [(AssetKind.DATATABLE.value, down)])
        assert result[(AssetKind.DATATABLE.value, down)] == StalenessStatus.FRESH

    def test_any_newer_upstream_triggers_stale(self, db_session: Session) -> None:
        """Multiple upstreams: stale if ANY is newer than the asset."""
        now = datetime.now(timezone.utc)
        old_up = uuid.uuid4()
        new_up = uuid.uuid4()
        down = uuid.uuid4()
        _mat(db_session, AssetKind.DOCUMENT, old_up, now - timedelta(days=2))
        _mat(db_session, AssetKind.DOCUMENT, new_up, now)
        _mat(db_session, AssetKind.DATATABLE, down, now - timedelta(hours=1))
        _edge(
            db_session,
            (AssetKind.DOCUMENT, old_up),
            (AssetKind.DATATABLE, down),
        )
        _edge(
            db_session,
            (AssetKind.DOCUMENT, new_up),
            (AssetKind.DATATABLE, down),
        )
        db_session.flush()
        result = compute_staleness(db_session, [(AssetKind.DATATABLE.value, down)])
        assert result[(AssetKind.DATATABLE.value, down)] == StalenessStatus.STALE

    def test_batch_classifies_heterogeneous_refs(self, db_session: Session) -> None:
        """One aggregate query returns a full map across a mixed
        visible page."""
        now = datetime.now(timezone.utc)
        a = uuid.uuid4()  # fresh
        b = uuid.uuid4()  # stale
        c = uuid.uuid4()  # unknown
        _mat(db_session, AssetKind.DOCUMENT, a, now)
        _mat(db_session, AssetKind.DATATABLE, b, now - timedelta(hours=2))
        up_of_b = uuid.uuid4()
        _mat(db_session, AssetKind.DOCUMENT, up_of_b, now)
        _edge(
            db_session,
            (AssetKind.DOCUMENT, up_of_b),
            (AssetKind.DATATABLE, b),
        )
        db_session.flush()

        result = compute_staleness(
            db_session,
            [
                (AssetKind.DOCUMENT.value, a),
                (AssetKind.DATATABLE.value, b),
                (AssetKind.ENTITY.value, c),
            ],
        )
        assert result[(AssetKind.DOCUMENT.value, a)] == StalenessStatus.FRESH
        assert result[(AssetKind.DATATABLE.value, b)] == StalenessStatus.STALE
        assert result[(AssetKind.ENTITY.value, c)] == StalenessStatus.UNKNOWN

    def test_tenant_isolation(self, db_session: Session) -> None:
        """A stale upstream in tenant A must not affect tenant B's
        asset that happens to share the downstream UUID."""
        now = datetime.now(timezone.utc)
        tenant_a = uuid.uuid4()
        up = uuid.uuid4()
        down = uuid.uuid4()
        # Tenant A chain: upstream newer than downstream → would be stale.
        _mat(
            db_session,
            AssetKind.DOCUMENT,
            up,
            now,
            tenant_id=tenant_a,
        )
        _mat(
            db_session,
            AssetKind.DATATABLE,
            down,
            now - timedelta(hours=2),
            tenant_id=tenant_a,
        )
        _edge(
            db_session,
            (AssetKind.DOCUMENT, up),
            (AssetKind.DATATABLE, down),
            tenant_id=tenant_a,
        )
        db_session.flush()

        # Asking with tenant_id=None (NULL rows only) won't see any of
        # the seeded rows.
        result = compute_staleness(db_session, [(AssetKind.DATATABLE.value, down)])
        assert result[(AssetKind.DATATABLE.value, down)] == StalenessStatus.UNKNOWN

        # Asking with tenant_a does see them and reports stale.
        result_a = compute_staleness(
            db_session,
            [(AssetKind.DATATABLE.value, down)],
            tenant_id=tenant_a,
        )
        assert result_a[(AssetKind.DATATABLE.value, down)] == StalenessStatus.STALE


def _node(
    session: Session, kind: AssetKind, emitted_at: datetime | None
) -> tuple[AssetKind, uuid.UUID]:
    node = (kind, uuid.uuid4())
    if emitted_at is not None:
        _mat(session, kind, node[1], emitted_at)
    return node


def _chain(session: Session, *nodes: tuple[AssetKind, uuid.UUID]) -> None:
    for up, down in zip(nodes, nodes[1:]):
        _edge(session, up, down)


def _ref(node: tuple[AssetKind, uuid.UUID]) -> tuple[str, uuid.UUID]:
    return (node[0].value, node[1])


def _verdict(verdict: StalenessVerdict) -> tuple[StalenessStatus, tuple[str, uuid.UUID] | None]:
    return (verdict.status, verdict.pending_on)


class TestUpstreamPending:
    """Transitive staleness: a stale step above the asset is on its way."""

    def test_shared_producer_is_expanded_once(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from backend.modules.lineage import staleness

        now = datetime.now(timezone.utc)
        source = _node(db_session, AssetKind.CONNECTOR, now)
        table = _node(db_session, AssetKind.DATATABLE, now - timedelta(hours=3))
        left = _node(db_session, AssetKind.TRANSFORM, now - timedelta(hours=2))
        right = _node(db_session, AssetKind.TRANSFORM, now - timedelta(hours=2))
        entity = _node(db_session, AssetKind.ENTITY, now - timedelta(hours=1))
        _chain(db_session, source, table, left, entity)
        _chain(db_session, table, right, entity)
        db_session.flush()
        original = staleness._ref_rows
        expanded = []

        def capture_frontier(refs, name):
            if name == "staleness_frontier":
                expanded.extend(refs)
            return original(refs, name)

        monkeypatch.setattr(staleness, "_ref_rows", capture_frontier)
        verdict = compute_staleness_verdicts(db_session, [_ref(entity)])[_ref(entity)]

        assert _verdict(verdict) == (StalenessStatus.UPSTREAM_PENDING, _ref(table))
        assert len(expanded) == len(set(expanded)) == 5
        assert set(expanded) == {_ref(node) for node in (source, table, left, right, entity)}

    def test_two_hop_pending_names_the_intermediate(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        source = _node(db_session, AssetKind.CONNECTOR, now)
        table = _node(db_session, AssetKind.DATATABLE, now - timedelta(hours=2))
        entity = _node(db_session, AssetKind.ENTITY, now - timedelta(hours=1))
        _chain(db_session, source, table, entity)
        db_session.flush()

        verdicts = compute_staleness_verdicts(db_session, [_ref(entity), _ref(table)])

        assert _verdict(verdicts[_ref(table)]) == (StalenessStatus.STALE, None)
        assert _verdict(verdicts[_ref(entity)]) == (StalenessStatus.UPSTREAM_PENDING, _ref(table))

    def test_compares_ancestor_with_intermediate_not_with_asset(self, db_session: Session) -> None:
        """The source changed after the table read it, even though the
        entity itself was written later than the source."""
        now = datetime.now(timezone.utc)
        source = _node(db_session, AssetKind.CONNECTOR, now - timedelta(hours=1))
        table = _node(db_session, AssetKind.DATATABLE, now - timedelta(hours=3))
        entity = _node(db_session, AssetKind.ENTITY, now)
        _chain(db_session, source, table, entity)
        db_session.flush()

        result = compute_staleness(db_session, [_ref(entity)])

        assert result[_ref(entity)] == StalenessStatus.UPSTREAM_PENDING

    def test_absorbed_refresh_is_not_pending(self, db_session: Session) -> None:
        """Each step already consumed its producer's latest output, so the
        source refresh has fully propagated and nothing is on its way."""
        now = datetime.now(timezone.utc)
        source = _node(db_session, AssetKind.CONNECTOR, now - timedelta(hours=4))
        table = _node(db_session, AssetKind.DATATABLE, now - timedelta(hours=3))
        transform = _node(db_session, AssetKind.TRANSFORM, now - timedelta(hours=2))
        entity = _node(db_session, AssetKind.ENTITY, now - timedelta(hours=1))
        _chain(db_session, source, table, transform, entity)
        db_session.flush()

        verdicts = compute_staleness_verdicts(db_session, [_ref(entity), _ref(transform)])

        assert _verdict(verdicts[_ref(entity)]) == (StalenessStatus.FRESH, None)
        assert _verdict(verdicts[_ref(transform)]) == (StalenessStatus.FRESH, None)

    def test_pending_crosses_intermediates_that_are_not_behind(self, db_session: Session) -> None:
        """The transform ran after the table last ran, so that edge is not
        behind, but the table itself has an unconsumed source refresh."""
        now = datetime.now(timezone.utc)
        source = _node(db_session, AssetKind.CONNECTOR, now)
        table = _node(db_session, AssetKind.DATATABLE, now - timedelta(hours=3))
        transform = _node(db_session, AssetKind.TRANSFORM, now - timedelta(hours=2))
        entity = _node(db_session, AssetKind.ENTITY, now - timedelta(hours=1))
        _chain(db_session, source, table, transform, entity)
        db_session.flush()

        verdict = compute_staleness_verdicts(db_session, [_ref(entity)])[_ref(entity)]

        assert _verdict(verdict) == (StalenessStatus.UPSTREAM_PENDING, _ref(table))

    def test_own_stale_edge_wins_over_pending(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        source = _node(db_session, AssetKind.CONNECTOR, now)
        table = _node(db_session, AssetKind.DATATABLE, now - timedelta(hours=3))
        entity = _node(db_session, AssetKind.ENTITY, now - timedelta(hours=4))
        _chain(db_session, source, table, entity)
        db_session.flush()

        assert compute_staleness(db_session, [_ref(entity)])[_ref(entity)] == StalenessStatus.STALE

    def test_nearest_stale_ancestor_is_reported(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        source = _node(db_session, AssetKind.CONNECTOR, now)
        raw = _node(db_session, AssetKind.DATATABLE, now - timedelta(hours=5))
        transform = _node(db_session, AssetKind.TRANSFORM, now - timedelta(hours=4))
        derived = _node(db_session, AssetKind.DATATABLE, now - timedelta(hours=6))
        entity = _node(db_session, AssetKind.ENTITY, now - timedelta(hours=1))
        _chain(db_session, source, raw, transform, derived, entity)
        db_session.flush()

        verdict = compute_staleness_verdicts(db_session, [_ref(entity)])[_ref(entity)]

        assert verdict.pending_on == _ref(derived)

    def test_unmaterialized_intermediate_is_walked_through(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        source = _node(db_session, AssetKind.CONNECTOR, now)
        table = _node(db_session, AssetKind.DATATABLE, now - timedelta(hours=3))
        transform = _node(db_session, AssetKind.TRANSFORM, None)
        entity = _node(db_session, AssetKind.ENTITY, now - timedelta(hours=1))
        _chain(db_session, source, table, transform, entity)
        db_session.flush()

        result = compute_staleness(db_session, [_ref(entity), _ref(transform)])

        assert result[_ref(entity)] == StalenessStatus.UPSTREAM_PENDING
        assert result[_ref(transform)] == StalenessStatus.UNKNOWN

    def test_unknown_when_asset_has_no_materialization(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        source = _node(db_session, AssetKind.CONNECTOR, now)
        table = _node(db_session, AssetKind.DATATABLE, now - timedelta(hours=3))
        entity = _node(db_session, AssetKind.ENTITY, None)
        _chain(db_session, source, table, entity)
        db_session.flush()

        verdict = compute_staleness_verdicts(db_session, [_ref(entity)])[_ref(entity)]

        assert _verdict(verdict) == (StalenessStatus.UNKNOWN, None)

    def test_cycle_above_asset_terminates_and_propagates(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        source = _node(db_session, AssetKind.CONNECTOR, now)
        left = _node(db_session, AssetKind.DATATABLE, now - timedelta(hours=3))
        right = _node(db_session, AssetKind.TRANSFORM, now - timedelta(hours=2))
        entity = _node(db_session, AssetKind.ENTITY, now - timedelta(hours=1))
        _chain(db_session, source, left, right, left)
        _edge(db_session, right, entity)
        db_session.flush()

        verdict = compute_staleness_verdicts(db_session, [_ref(entity)])[_ref(entity)]

        assert _verdict(verdict) == (StalenessStatus.UPSTREAM_PENDING, _ref(left))

    def test_cycle_without_behind_edge_is_fresh(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        left = _node(db_session, AssetKind.DATATABLE, now - timedelta(hours=3))
        right = _node(db_session, AssetKind.TRANSFORM, now - timedelta(hours=3))
        entity = _node(db_session, AssetKind.ENTITY, now)
        _chain(db_session, left, right, left)
        _edge(db_session, right, entity)
        db_session.flush()

        assert compute_staleness(db_session, [_ref(entity)])[_ref(entity)] == StalenessStatus.FRESH

    def test_asset_inside_cycle_is_stale_when_its_producer_is_newer(
        self, db_session: Session
    ) -> None:
        now = datetime.now(timezone.utc)
        table = _node(db_session, AssetKind.DATATABLE, now - timedelta(hours=2))
        transform = _node(db_session, AssetKind.TRANSFORM, now - timedelta(hours=1))
        _chain(db_session, table, transform, table)
        db_session.flush()

        result = compute_staleness(db_session, [_ref(table), _ref(transform)])

        assert result[_ref(table)] == StalenessStatus.STALE
        assert result[_ref(transform)] == StalenessStatus.UPSTREAM_PENDING

    @pytest.mark.parametrize(
        ("hops", "expected"),
        [
            (MAX_LINEAGE_DEPTH, StalenessStatus.UPSTREAM_PENDING),
            (MAX_LINEAGE_DEPTH + 1, StalenessStatus.FRESH),
        ],
    )
    def test_depth_cap(self, db_session: Session, hops: int, expected: StalenessStatus) -> None:
        """The newer producer counts when it is at most MAX_LINEAGE_DEPTH
        edges above the asset."""
        now = datetime.now(timezone.utc)
        source = _node(db_session, AssetKind.CONNECTOR, now)
        stale = _node(db_session, AssetKind.DATATABLE, now - timedelta(days=2))
        middle = [
            _node(db_session, AssetKind.TRANSFORM, now - timedelta(hours=40 - step))
            for step in range(hops - 2)
        ]
        entity = _node(db_session, AssetKind.ENTITY, now - timedelta(hours=1))
        _chain(db_session, source, stale, *middle, entity)
        db_session.flush()

        assert compute_staleness(db_session, [_ref(entity)])[_ref(entity)] == expected

    def test_other_tenant_lineage_does_not_propagate(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        tenant = uuid.uuid4()
        other = uuid.uuid4()
        source = (AssetKind.CONNECTOR, uuid.uuid4())
        table = (AssetKind.DATATABLE, uuid.uuid4())
        entity = (AssetKind.ENTITY, uuid.uuid4())
        for node, at in ((source, now), (table, now - timedelta(hours=3))):
            _mat(db_session, node[0], node[1], at, tenant_id=tenant)
        _mat(db_session, entity[0], entity[1], now - timedelta(hours=1), tenant_id=tenant)
        _edge(db_session, source, table, tenant_id=tenant)
        _edge(db_session, table, entity, tenant_id=other)
        db_session.flush()

        result = compute_staleness(db_session, [_ref(entity)], tenant_id=tenant)

        assert result[_ref(entity)] == StalenessStatus.FRESH

    def test_restores_jit_setting(self, db_session: Session) -> None:
        asset_id = uuid.uuid4()
        _mat(db_session, AssetKind.ENTITY, asset_id, datetime.now(timezone.utc))
        db_session.flush()
        before = db_session.execute(text("SHOW jit")).scalar_one()
        compute_staleness(db_session, [(AssetKind.ENTITY.value, asset_id)])
        assert db_session.execute(text("SHOW jit")).scalar_one() == before
