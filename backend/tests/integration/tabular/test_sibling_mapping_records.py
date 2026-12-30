"""Mappings that split one table by row filter keep each other's records, and one that
replaces them brings every record back."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.models.base import utcnow
from backend.models.knowledge.entities import ARCHIVE_REASON_USER
from backend.modules.ontology.tabular_mapping.service import create_manual_tabular_mapping
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403

pytestmark = pytest.mark.integration


class Claims:
    """One table of claims about people and places, one record per row."""

    def __init__(self, session: Session, project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
        self.session, self.project, self.monkeypatch = session, project, monkeypatch
        _seed_ontology(
            session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["claim"]
        )
        self.table = _datatable(
            session,
            project,
            name="Claims",
            columns=_columns("id", "kind", "note"),
            pk_columns=["id"],
            row_count=4,
        )
        self.rows = [
            {"id": "1", "kind": "person", "note": "met"},
            {"id": "2", "kind": "person", "note": "knew"},
            {"id": "3", "kind": "place", "note": "visited"},
            {"id": "4", "kind": "place", "note": "left"},
        ]

    def mapping(self, kind: str | None = None) -> TabularOntologyMapping:
        config: dict[str, Any] = {
            "entity_type": "claim",
            "identity_columns": ["id"],
            "name_column": "id",
            "aggregation": "row_per_entity",
            "property_mappings": [{"property": "note", "column": "note"}],
            "relationship_mappings": [],
        }
        if kind is not None:
            config["row_filter"] = {"kind": kind}
        mapping = create_manual_tabular_mapping(
            self.session,
            datatable=self.table,
            project_id=self.project.id,
            tenant_id=self.project.tenant_id,
            actor_id=self.project.owner_id,
            mapping_config=config,
            title=kind or "all",
            proposed_by="test",
        )
        self.session.commit()
        return mapping

    def sync(self, mapping: TabularOntologyMapping) -> None:
        _patch_rows(self.monkeypatch, {self.table.id: self.rows})
        run = materialize_tabular_ontology_mapping(
            self.session,
            mapping=mapping,
            datatable=self.table,
            tenant_id=self.project.tenant_id,
            actor_id=self.project.owner_id,
        )
        self.session.commit()
        assert run.status == "completed", run.error
        self.session.expire_all()

    def retire(self, *mappings: TabularOntologyMapping) -> None:
        for mapping in mappings:
            mapping.status = "retired"
            self.session.add(mapping)
        self.session.commit()

    @property
    def live(self) -> dict[str, str]:
        return {
            entity.canonical_name: entity.properties["note"]
            for entity in _entities(self.session, self.project)
            if entity.archived_at is None
        }


ALL = {"1": "met", "2": "knew", "3": "visited", "4": "left"}


@pytest.fixture
def claims(db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch) -> Claims:
    return Claims(db_session, project, monkeypatch)


def test_a_sync_keeps_the_records_of_its_siblings(claims: Claims) -> None:
    people, places = claims.mapping("person"), claims.mapping("place")

    claims.sync(people)
    claims.sync(places)
    assert claims.live == ALL
    claims.sync(people)
    assert claims.live == ALL


def test_a_sync_still_removes_its_own_rows_that_left(claims: Claims) -> None:
    people, places = claims.mapping("person"), claims.mapping("place")
    claims.sync(people)
    claims.sync(places)

    claims.rows = [row for row in claims.rows if row["id"] not in ("2", "4")]
    claims.sync(people)
    claims.sync(places)

    assert claims.live == {"1": "met", "3": "visited"}


def test_one_mapping_that_replaces_retired_ones_brings_back_and_updates_every_record(
    claims: Claims,
) -> None:
    people, places = claims.mapping("person"), claims.mapping("place")
    claims.sync(people)
    claims.sync(places)
    before = {entity.id for entity in _entities(claims.session, claims.project)}
    for entity in _entities(claims.session, claims.project):
        if entity.canonical_name in ("3", "4"):
            entity.archived_at = utcnow()
            entity.archived_reason = "source_removed"
            claims.session.add(entity)
    claims.session.commit()
    claims.retire(people, places)

    everything = claims.mapping()
    claims.rows[0]["note"] = "met twice"
    claims.sync(everything)

    assert claims.live == {**ALL, "1": "met twice"}
    entities = _entities(claims.session, claims.project)
    assert {entity.id for entity in entities} == before
    assert {entity.source_mapping_id for entity in entities} == {everything.id}


def test_a_record_a_person_removed_is_not_brought_back_by_another_mapping(
    claims: Claims,
) -> None:
    people = claims.mapping("person")
    claims.sync(people)
    removed = _entities(claims.session, claims.project)[0]
    removed.archived_at = utcnow()
    removed.archived_reason = ARCHIVE_REASON_USER
    claims.session.add(removed)
    claims.session.commit()

    claims.sync(claims.mapping())

    assert claims.live == {name: note for name, note in ALL.items() if name != "1"}
