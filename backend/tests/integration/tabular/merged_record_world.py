"""Worlds where resolution folded one person's spellings into one record."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.modules.ontology.active_revision_access import (
    set_active_entity_graph_revision_pointer,
)
from backend.modules.ontology.identity_resolution import service as ir
from backend.tests.integration.tabular import tabular_ontology_materialization_helpers as sheets
from backend.tests.unit.access.test_tabular_mapping_missing_source_row_policy import (
    _run_cleanup,
    _seed_two_row_mapping,
)


def merge_records(session: Session, project: Project, survivor: Entity, *members: Entity) -> None:
    """Fold ``members`` into ``survivor`` the way an activated resolution leaves them."""
    baseline = ir.ensure_baseline_entity_graph_revision(
        session, tenant_id=project.tenant_id, project_id=project.id
    )
    baseline.status = GRAPH_REVISION_INACTIVE
    session.flush()
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=baseline.revision_number + 1,
        parent_revision_id=baseline.id,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="entity_resolution_run",
    )
    session.add(revision)
    session.flush()
    for member in members:
        session.add(
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=survivor.id,
                member_entity_id=member.id,
                membership_status="merged",
            )
        )
        member.archived_at = utcnow()
        member.archived_reason = "merge"
        session.add(member)
    set_active_entity_graph_revision_pointer(session, revision=revision)
    session.commit()


class World:
    """The roster's record of the player, ``survivor``, whose row p-2 has vanished."""

    def __init__(self, session: Session, project: Project, policy: str | None = None) -> None:
        self.session = session
        self.project = project
        seeded = _seed_two_row_mapping(session, project, policy=policy)
        self.table, self.mapping, self.run, self.teammate, self.survivor = seeded

    def sync(self) -> None:
        # The shared cleanup harness writes no projection run, so each pass drops
        # the teammate's row as stale; put it back for the next one.
        listed = self.session.exec(
            select(EntityTabularContribution).where(
                EntityTabularContribution.mapping_id == self.mapping.id,
                EntityTabularContribution.row_key == "p-1",
            )
        ).first()
        if listed is None:
            self.list_on(self.mapping, self.run.id, self.teammate, "p-1")
        _run_cleanup(
            self.session,
            project=self.project,
            datatable=self.table,
            mapping=self.mapping,
            present_entity=self.teammate,
        )
        self.session.refresh(self.survivor)

    @property
    def removed(self) -> bool:
        self.session.refresh(self.survivor)
        return self.survivor.archived_at is not None

    def entity(self, name: str, **values: object) -> Entity:
        entity = Entity(
            tenant_id=self.project.tenant_id,
            project_id=self.project.id,
            entity_type="player",
            canonical_name=name,
            properties={},
            **values,
        )
        self.session.add(entity)
        self.session.flush()
        return entity

    def list_on(
        self, mapping: TabularOntologyMapping, run_id: uuid.UUID, entity: Entity, row_key: str
    ) -> EntityTabularContribution:
        row = EntityTabularContribution(
            tenant_id=self.project.tenant_id,
            project_id=self.project.id,
            datatable_id=mapping.datatable_id,
            mapping_id=mapping.id,
            materialization_run_id=run_id,
            entity_id=entity.id,
            row_key=row_key,
        )
        self.session.add(row)
        self.session.commit()
        return row

    def merge(self, *members: Entity) -> None:
        merge_records(self.session, self.project, self.survivor, *members)


class Sheets:
    """A roster, a contracts sheet's own people, and agreements that name those people.

    Runs the real sync. The agreements look their person up through the
    contracts sheet, whose record is folded into the roster's.
    """

    def __init__(
        self,
        session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
        *,
        with_details: bool = False,
    ) -> None:
        self.session, self.project, self.monkeypatch = session, project, monkeypatch
        self.jersey = "11"
        sheets._seed_ontology(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_types=["player", "agreement"],
            relationship_types=[("agreement_for", "agreement", "player")],
        )
        people = {"entity_type": "player", "identity_columns": ["name"], "name_column": "name"}
        detail = {"roster": [], "contracts": []}
        if with_details:
            detail = {"roster": ["jersey"], "contracts": ["agent"]}
        self.roster = self._sheet(
            "Roster",
            ["name", *detail["roster"]],
            people | self._properties(*detail["roster"]),
        )
        self.contracts = self._sheet(
            "Contracts people",
            ["name", *detail["contracts"]],
            people | self._properties(*detail["contracts"]),
        )
        self.agreements = self._sheet(
            "Agreements",
            ["agreement_id", "name"],
            {
                "entity_type": "agreement",
                "identity_columns": ["agreement_id"],
                "name_column": "agreement_id",
                "relationship_mappings": [
                    {
                        "relationship_type": "agreement_for",
                        "source_columns": ["name"],
                        "target_mapping_id": str(self.contracts[1].id),
                        "target_identity_columns": ["name"],
                        "target_entity_type": "player",
                    }
                ],
            },
        )
        self.roster_names = ["Nole Vansen", "Ana Ruiz"]
        self.contract_names = ["Nole Vansen", "Ben Okoye"]
        self.sync(self.roster, self.contracts)
        self.player = self._player(self.roster)
        self.folded = self._player(self.contracts)
        merge_records(session, project, self.player, self.folded)
        self.sync(self.agreements)

    @staticmethod
    def _properties(*names: str) -> dict:
        return {"property_mappings": [{"property": name, "column": name} for name in names]}

    def _sheet(self, name: str, columns: list[str], config: dict) -> tuple:
        table = sheets._datatable(
            self.session,
            self.project,
            name=name,
            columns=sheets._columns(*columns),
            pk_columns=columns[:1],
            row_count=1,
        )
        return table, sheets._mapping(self.session, table, **config)

    def sync(self, *sources: tuple) -> None:
        sheets._patch_rows(
            self.monkeypatch,
            {
                self.roster[0].id: [
                    {"name": name, "jersey": self.jersey} for name in self.roster_names
                ],
                self.contracts[0].id: [
                    {"name": name, "agent": "Lee"} for name in self.contract_names
                ],
                self.agreements[0].id: [{"agreement_id": "A-1", "name": "Nole Vansen"}],
            },
        )
        for table, mapping in sources:
            run = sheets.materialize_tabular_ontology_mapping(
                self.session,
                mapping=mapping,
                datatable=table,
                tenant_id=self.project.tenant_id,
                actor_id=self.project.owner_id,
            )
            self.session.commit()
            assert run.status == "completed"
        self.session.expire_all()

    def _player(self, source: tuple) -> Entity:
        return self.session.exec(
            select(Entity).where(
                Entity.canonical_name == "Nole Vansen", Entity.source_mapping_id == source[1].id
            )
        ).one()

    def agreement_names_player(self) -> bool:
        links = self.session.exec(
            select(EntityRelationship.to_entity_id).where(
                EntityRelationship.project_id == self.project.id,
                EntityRelationship.relationship_type == "agreement_for",
            )
        ).all()
        return links == [self.player.id]


def other_sheet(world: World) -> tuple[World, Entity]:
    other = World(world.session, world.project)
    member = other.survivor
    member.canonical_name = "Player, Respelled"
    world.session.add(member)
    world.session.commit()
    return other, member
