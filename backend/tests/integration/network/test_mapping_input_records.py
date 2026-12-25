"""Source approvals scan every complete record their sheet wrote, bundles deduplicated."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.assets.materializations import AssetMaterialization
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.project_branches import ProjectBranch
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    tabular_relationship_projector_id,
)
from backend.modules.permissions.data_access.mapping_input_records import (
    mapping_record_count,
    mapping_record_positions,
)
from backend.modules.permissions.data_access.record_source import record_pages, records_by_id
from backend.tests.integration.access.test_access_change_sets import world as world
from backend.tests.integration.access.test_access_mapping_approval_syncs import _approve_coach
from backend.tests.integration.access.test_bundled_relationship_access import Source, _entity
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def _materialization(session, f, source):
    value = AssetMaterialization(
        tenant_id=f.tenant, project_id=f.project, asset_kind="datatable", asset_id=source.table.id
    )
    session.add(value)
    session.flush()
    return value.id


def _matching(session, f, kind, mapping):
    return [
        r
        for page in record_pages(
            session, f.project, kind, limit=1, include_archived=True, include_branches=True
        )
        for r in page
        if str(r.get("source_mapping_id")) == str(mapping)
    ]


def _selected(session, f, kind, mapping):
    return [
        r
        for page, _ in mapping_record_positions(session, f.project, kind, mapping, limit=1)
        for r in page
    ]


def test_mapping_scan_keeps_every_sync_of_the_sheet_and_ignores_other_writers(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        source, other = Source(session, f), Source(session, f)
        revision, previous = (
            _materialization(session, f, source),
            _materialization(session, f, source),
        )
        long_value = "complete evidence " * 10000
        exact = Entity(
            tenant_id=f.tenant,
            project_id=f.project,
            canonical_name="Current",
            entity_type="person",
            source_mapping_id=source.mapping.id,
            source_materialization_id=revision,
            properties={"evidence": long_value},
            archived_at=datetime.now(UTC),
        )
        stale = Entity(
            tenant_id=f.tenant,
            project_id=f.project,
            canonical_name="Old revision",
            entity_type="person",
            source_mapping_id=source.mapping.id,
            source_materialization_id=previous,
        )
        unrelated = Entity(
            tenant_id=f.tenant,
            project_id=f.project,
            canonical_name="Other source",
            entity_type="person",
            source_mapping_id=other.mapping.id,
            source_materialization_id=revision,
        )
        session.add_all([exact, stale, unrelated])
        session.commit()
        mapping, exact_id, stale_id, other_id = (
            source.mapping.id,
            exact.id,
            stale.id,
            unrelated.id,
        )
        expected = _matching(session, f, AssetKind.ENTITY, mapping)
        session.rollback()
        with Session(owner_engine) as writer:
            writer.execute(
                text("SELECT id FROM entities WHERE id=:id FOR UPDATE"), {"id": other_id}
            )
            actual = _selected(session, f, AssetKind.ENTITY, mapping)
            assert actual == expected
            # A record an earlier sync wrote is the same sheet's record.
            assert sorted(r["id"] for r in actual) == sorted([str(exact_id), str(stale_id)])
            assert (
                next(r for r in actual if r["id"] == str(exact_id))["properties"]["evidence"]
                == long_value
            )
            assert mapping_record_count(session, f.project, AssetKind.ENTITY, mapping) == 2
        assert _selected(session, f, AssetKind.DATATABLE, mapping) == []
        assert mapping_record_count(session, f.project, AssetKind.DATATABLE, mapping) == 0


def test_mapping_scan_preserves_bundle_deduplication_and_branch_records(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        source, other = Source(session, f), Source(session, f)
        root, target = _entity(f, "contract", "Contract"), _entity(f, "athlete_record", "Athlete")
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Draft")
        session.add_all([root, target, branch])
        session.flush()
        duplicate, own, foreign, branch_edge = (uuid.uuid4() for _ in range(4))
        source.bundle(session, root.id, [(duplicate, target.id), (own, target.id)])
        other.bundle(session, root.id, [(duplicate, target.id), (foreign, target.id)])
        source.bundle(session, root.id, [(branch_edge, target.id)], branch=branch.id)
        session.commit()
        expected = _matching(session, f, AssetKind.RELATIONSHIP, source.mapping.id)
        actual = _selected(session, f, AssetKind.RELATIONSHIP, source.mapping.id)
        assert actual == expected
        identifiers = {r["id"] for r in actual}
        assert {str(own), str(branch_edge)} <= identifiers
        assert str(foreign) not in identifiers
        assert str(foreign) in {
            r["id"] for r in _selected(session, f, AssetKind.RELATIONSHIP, other.mapping.id)
        }
        assert (
            len(actual)
            <= mapping_record_count(session, f.project, AssetKind.RELATIONSHIP, source.mapping.id)
            <= 3
        )


def test_mapping_scan_finds_plain_relationships_its_join_projector_wrote(
    owner_engine, access_fixture
):
    """A relationship row names no mapping; the sheet's contribution does."""
    f = access_fixture
    with Session(owner_engine) as session:
        source, other = Source(session, f), Source(session, f)
        person, tier = _entity(f, "staff_member", "Staff"), _entity(f, "access_tier", "Finance")
        session.add_all([person, tier])
        session.flush()

        def written_by(mapping_id, *, status="active", stamped=True):
            edge = EntityRelationship(
                tenant_id=f.tenant,
                project_id=f.project,
                from_entity_id=person.id,
                to_entity_id=tier.id,
                relationship_type="has_access_tier",
            )
            session.add(edge)
            session.flush()
            if mapping_id is None:
                return str(edge.id)
            projector = tabular_relationship_projector_id(mapping_id)
            # Only the sheet's own runs stamp its mapping; a reviewed fact
            # can name any projector but never gets the stamp.
            run = OntologyProjectionRun(
                tenant_id=f.tenant,
                project_id=f.project,
                source_asset_kind="datatable",
                source_asset_id=source.table.id,
                projector_id=projector,
                write_scope=projector,
                metadata_json={"mapping_id": str(mapping_id)} if stamped else {},
            )
            session.add(run)
            session.flush()
            session.add(
                OntologyRelationshipContribution(
                    tenant_id=f.tenant,
                    project_id=f.project,
                    source_asset_kind="datatable",
                    source_asset_id=source.table.id,
                    contribution_key=f"row-{edge.id}",
                    relationship_type="has_access_tier",
                    from_entity_id=person.id,
                    to_entity_id=tier.id,
                    relationship_id=edge.id,
                    projection_run_id=run.id,
                    projector_id=projector,
                    write_scope=projector,
                    status=status,
                )
            )
            return str(edge.id)

        own = written_by(source.mapping.id)
        foreign = written_by(other.mapping.id)
        written_by(source.mapping.id, status="superseded")
        forged = written_by(source.mapping.id, stamped=False)
        manual = written_by(None)
        session.commit()

        actual = _selected(session, f, AssetKind.RELATIONSHIP, source.mapping.id)
        assert {r["id"] for r in actual} == {own}
        # The approval worker keeps only rows that name its mapping.
        assert {r["source_mapping_id"] for r in actual} == {str(source.mapping.id)}
        assert {
            r["id"] for r in _selected(session, f, AssetKind.RELATIONSHIP, other.mapping.id)
        } == {foreign}
        assert (
            mapping_record_count(session, f.project, AssetKind.RELATIONSHIP, source.mapping.id) == 1
        )
        # Every loaded relationship names the sheets that assert it, so a hold
        # names the sheet to confirm rather than an edit in Lodge.
        loaded = {
            r["id"]: r["source_mapping_ids"]
            for r in records_by_id(
                session,
                f.project,
                AssetKind.RELATIONSHIP,
                [uuid.UUID(own), uuid.UUID(forged), uuid.UUID(manual)],
            )
        }
        assert loaded == {own: [str(source.mapping.id)], forged: [], manual: []}


def test_actual_approval_worker_does_not_scan_unrelated_project_records(owner_engine, world):
    f, ids, engine = world
    _mapping, _rule, approval = _approve_coach(engine, owner_engine, f, ids)
    with Session(owner_engine) as session:
        job = session.execute(
            text(
                "SELECT status,processed,total FROM access_work WHERE project_id=:p "
                "AND kind='input_approve' AND payload->>'approval_id'=:a"
            ),
            {"p": f.project, "a": str(approval)},
        ).one()
        assert job.status == "succeeded"
        assert job.processed == job.total == 0
