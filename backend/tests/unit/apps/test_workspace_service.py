"""Tests for workspace asset listing and filter behavior."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.models.assets.avatars import AssetAvatar
from backend.models.assets.tags import AssetTag
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import (
    AssetDescriptor,
    AssetKind,
    Freshness,
    count_project_assets,
    kind_facet_counts,
    list_project_assets,
)
from backend.tests.unit.apps.workspace_service_test_helpers import (
    _make_project,
    _make_user,
    _seed_heterogeneous_project,
)

pytestmark = pytest.mark.unit


class TestListProjectAssets:
    def test_returns_every_kind_in_project(self, db_session: Session) -> None:
        project, seeded_ids = _seed_heterogeneous_project(db_session)

        results = list_project_assets(db_session, project.id)

        assert len(results) == 4
        assert {r.kind for r in results} == {
            AssetKind.ENTITY,
            AssetKind.DOCUMENT,
            AssetKind.DATATABLE,
            AssetKind.TRANSFORM,
        }
        assert {r.id for r in results} == set(seeded_ids)

    def test_results_are_newest_first(self, db_session: Session) -> None:
        project, _ = _seed_heterogeneous_project(db_session)

        results = list_project_assets(db_session, project.id)

        timestamps = [r.updated_at for r in results]
        assert timestamps == sorted(timestamps, reverse=True)

    def test_filter_by_kind_narrows_results(self, db_session: Session) -> None:
        project, _ = _seed_heterogeneous_project(db_session)

        results = list_project_assets(
            db_session, project.id, kinds=[AssetKind.DOCUMENT, AssetKind.DATATABLE]
        )

        assert {r.kind for r in results} == {AssetKind.DOCUMENT, AssetKind.DATATABLE}

    def test_filter_accepts_string_kinds(self, db_session: Session) -> None:
        project, _ = _seed_heterogeneous_project(db_session)

        results = list_project_assets(db_session, project.id, kinds=["entity"])

        assert [r.kind for r in results] == [AssetKind.ENTITY]

    def test_avatar_lookup_uses_the_owning_project_tenant(self, db_session: Session) -> None:
        project, seeded_ids = _seed_heterogeneous_project(db_session)
        project.tenant_id = uuid.uuid4()
        db_session.add(
            AssetAvatar(
                tenant_id=project.tenant_id,
                project_id=project.id,
                asset_kind=AssetKind.ENTITY.value,
                asset_id=seeded_ids[0],
                object_key="asset-avatars/test/entity",
                content_type="image/png",
                size_bytes=4,
            )
        )
        db_session.flush()

        results = list_project_assets(db_session, project.id, kinds=[AssetKind.ENTITY])

        assert len(results) == 1
        assert results[0].avatar_url == f"/api/assets/entity/{seeded_ids[0]}/avatar"

    def test_avatar_only_listing_preserves_lightweight_metadata(self, db_session: Session) -> None:
        project, seeded_ids = _seed_heterogeneous_project(db_session)
        project.tenant_id = uuid.uuid4()
        db_session.add(
            AssetAvatar(
                tenant_id=project.tenant_id,
                project_id=project.id,
                asset_kind=AssetKind.ENTITY.value,
                asset_id=seeded_ids[0],
                object_key="asset-avatars/test/entity",
                content_type="image/png",
                size_bytes=4,
            )
        )
        db_session.flush()

        def list_entities(include_avatars: bool):
            return list_project_assets(
                db_session,
                project.id,
                kinds=[AssetKind.ENTITY],
                include_asset_details=False,
                include_avatars=include_avatars,
            )

        assert list_entities(False)[0].avatar_url is None
        result = list_entities(True)[0]
        assert result.avatar_url == f"/api/assets/entity/{seeded_ids[0]}/avatar"
        assert result.tags == []
        assert result.thumbnail is None

    def test_project_scope_excludes_other_projects(self, db_session: Session) -> None:
        project_a, _ = _seed_heterogeneous_project(db_session)
        project_b, _ = _seed_heterogeneous_project(db_session)

        a_ids = {r.id for r in list_project_assets(db_session, project_a.id)}
        b_ids = {r.id for r in list_project_assets(db_session, project_b.id)}

        assert a_ids.isdisjoint(b_ids)

    def test_empty_project_returns_empty_list(self, db_session: Session) -> None:
        user = _make_user(db_session)
        empty = _make_project(db_session, user.id)

        results = list_project_assets(db_session, empty.id)

        assert results == []

    def test_pagination_limit_and_offset(self, db_session: Session) -> None:
        project, _ = _seed_heterogeneous_project(db_session)

        first = list_project_assets(db_session, project.id, limit=2, offset=0)
        rest = list_project_assets(db_session, project.id, limit=2, offset=2)

        assert len(first) == 2
        assert len(rest) == 2
        assert {r.id for r in first}.isdisjoint({r.id for r in rest})


class TestDescriptorShape:
    def test_descriptor_carries_kind_specific_metadata(self, db_session: Session) -> None:
        project, _ = _seed_heterogeneous_project(db_session)

        results = list_project_assets(db_session, project.id)
        by_kind: dict[AssetKind, AssetDescriptor] = {r.kind: r for r in results}

        entity = by_kind[AssetKind.ENTITY]
        assert entity.name == "Alice"
        assert entity.size_metric == 7  # mention_count
        assert entity.source_ref is None

        document = by_kind[AssetKind.DOCUMENT]
        assert document.name == "interview-01.txt"
        assert document.size_metric == 3  # chunk_count

        datatable = by_kind[AssetKind.DATATABLE]
        assert datatable.name == "survey_results"
        assert datatable.size_metric == 120  # row_count

        transform = by_kind[AssetKind.TRANSFORM]
        assert transform.name == "pilot_analysis"
        assert transform.size_metric is None


class TestOwnerAndFreshnessFilters:
    def test_owner_filter_narrows_to_owned_rows(self, db_session: Session) -> None:
        # Only ``PublishedDataset`` currently exposes an owner column
        # (``published_by``) through the registry. Seed two publications
        # with different owners and confirm the filter picks one.
        from backend.models.publishing import PublishedDataset

        alice = _make_user(db_session)
        bob = _make_user(db_session)
        project = _make_project(db_session, alice.id)

        db_session.add_all(
            [
                PublishedDataset(
                    project_id=project.id,
                    source_type="network",
                    source_name_at_publish="net-a",
                    published_by=alice.id,
                    visibility="org",
                    label="Alice pub",
                ),
                PublishedDataset(
                    project_id=project.id,
                    source_type="network",
                    source_name_at_publish="net-b",
                    published_by=bob.id,
                    visibility="org",
                    label="Bob pub",
                ),
            ]
        )
        db_session.flush()

        alice_results = list_project_assets(db_session, project.id, owner_id=alice.id)
        bob_results = list_project_assets(db_session, project.id, owner_id=bob.id)

        assert len(alice_results) == 1
        assert alice_results[0].name == "Alice pub"
        assert len(bob_results) == 1
        assert bob_results[0].name == "Bob pub"

    def test_freshness_bucket_partitions_by_updated_at(self, db_session: Session) -> None:
        import datetime as dt

        project, _ = _seed_heterogeneous_project(db_session)

        # Seeded rows are all "fresh" (just created). Push one of them
        # backward in time so the three buckets are each populated.
        now = dt.datetime.now(dt.timezone.utc)
        tables = db_session.query(DataTable).filter(DataTable.project_id == project.id).all()
        assert len(tables) == 1
        tables[0].updated_at = now - dt.timedelta(days=60)  # stale
        db_session.flush()

        fresh = list_project_assets(db_session, project.id, freshness=Freshness.FRESH)
        stale = list_project_assets(db_session, project.id, freshness=Freshness.STALE)

        fresh_kinds = {r.kind for r in fresh}
        stale_kinds = {r.kind for r in stale}
        assert AssetKind.DATATABLE not in fresh_kinds
        assert stale_kinds == {AssetKind.DATATABLE}

    def test_count_matches_listed_rows(self, db_session: Session) -> None:
        project, _ = _seed_heterogeneous_project(db_session)

        total = count_project_assets(db_session, project.id)
        listed = list_project_assets(db_session, project.id)

        assert total == len(listed)

    def test_count_respects_filters(self, db_session: Session) -> None:
        project, _ = _seed_heterogeneous_project(db_session)

        narrowed = count_project_assets(db_session, project.id, kinds=[AssetKind.ENTITY])

        assert narrowed == 1


class TestTagFilterAndEmbed:
    def test_tags_embed_on_descriptor(self, db_session: Session) -> None:
        project, ids = _seed_heterogeneous_project(db_session)
        entity_id = ids[0]  # entity is first per _seed_heterogeneous_project
        db_session.add_all(
            [
                AssetTag(
                    project_id=project.id,
                    asset_kind="entity",
                    asset_id=entity_id,
                    label="vip",
                    color="#ff00ff",
                ),
                AssetTag(
                    project_id=project.id,
                    asset_kind="entity",
                    asset_id=entity_id,
                    label="verified",
                ),
            ]
        )
        db_session.flush()

        results = list_project_assets(db_session, project.id, kinds=[AssetKind.ENTITY])
        assert len(results) == 1
        labels = {t.label for t in results[0].tags}
        assert labels == {"vip", "verified"}

    def test_tag_filter_and_semantics(self, db_session: Session) -> None:
        project, ids = _seed_heterogeneous_project(db_session)
        entity_id, document_id, *_ = ids

        # Entity has "vip" + "verified"; Document has only "vip".
        db_session.add_all(
            [
                AssetTag(
                    project_id=project.id, asset_kind="entity", asset_id=entity_id, label="vip"
                ),
                AssetTag(
                    project_id=project.id, asset_kind="entity", asset_id=entity_id, label="verified"
                ),
                AssetTag(
                    project_id=project.id, asset_kind="document", asset_id=document_id, label="vip"
                ),
            ]
        )
        db_session.flush()

        both = list_project_assets(db_session, project.id, tags=["vip", "verified"])
        # Only the entity carries BOTH labels.
        assert len(both) == 1
        assert both[0].kind is AssetKind.ENTITY

        single = list_project_assets(db_session, project.id, tags=["vip"])
        kinds = {a.kind for a in single}
        assert kinds == {AssetKind.ENTITY, AssetKind.DOCUMENT}

    def test_tag_filter_short_circuits_when_nothing_matches(self, db_session: Session) -> None:
        project, _ = _seed_heterogeneous_project(db_session)

        results = list_project_assets(db_session, project.id, tags=["no-such-label"])
        assert results == []

    def test_count_respects_tag_filter(self, db_session: Session) -> None:
        project, ids = _seed_heterogeneous_project(db_session)
        db_session.add(
            AssetTag(
                project_id=project.id,
                asset_kind="entity",
                asset_id=ids[0],
                label="keep",
            )
        )
        db_session.flush()

        assert count_project_assets(db_session, project.id, tags=["keep"]) == 1
        assert count_project_assets(db_session, project.id, tags=["missing"]) == 0

    def test_kind_facet_counts_aggregate_before_union_and_respect_non_kind_filters(
        self, db_session: Session
    ) -> None:
        project, ids = _seed_heterogeneous_project(db_session)
        entity_id, document_id, *_ = ids
        db_session.add_all(
            [
                AssetTag(
                    project_id=project.id,
                    asset_kind="entity",
                    asset_id=entity_id,
                    label="review",
                ),
                AssetTag(
                    project_id=project.id,
                    asset_kind="document",
                    asset_id=document_id,
                    label="review",
                ),
            ]
        )
        db_session.flush()

        statements: list[str] = []

        def capture_sql(conn, cursor, statement, parameters, context, executemany) -> None:
            statements.append(statement)

        engine = db_session.get_bind()
        event.listen(engine, "before_cursor_execute", capture_sql)
        try:
            counts = kind_facet_counts(db_session, project.id, tags=["review"])
        finally:
            event.remove(engine, "before_cursor_execute", capture_sql)

        assert counts[AssetKind.ENTITY] == 1
        assert counts[AssetKind.DOCUMENT] == 1
        assert counts.get(AssetKind.DATATABLE, 0) == 0
        selects = [
            statement for statement in statements if statement.lstrip().upper().startswith("SELECT")
        ]
        # Tag refs, active entity revision visibility, and the bounded
        # aggregate are the three required reads.
        assert len(selects) <= 3
        facet_statement = selects[-1]
        assert "UNION ALL" in facet_statement
        assert "GROUP BY" not in facet_statement
        assert facet_statement.count("count(*) AS count") > 1
