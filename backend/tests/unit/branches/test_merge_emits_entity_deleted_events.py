"""A merge of duplicate entities tells event consumers which entities it retired.

A merge is a logical revision membership: the duplicate stays, archived behind
its keeper, and everything attached to it stays where it was stored. The
search indexer's CDC pipeline (``dispatch_recent_events``) and the operational
map only learn about an entity from a domain event naming it, and the archive
itself is bulk SQL that emits nothing per row. Without an ``asset.archive``
event per retired entity, its search document would stay live (not archived)
and map clients would keep drawing it as a separate object.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import principal_scope
from backend.core.project_branches.namespace import branch_owned_physical_id
from backend.models.assets.edges import AssetEdge
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    EntityIdentifierClaim,
    IdentityNamespace,
)
from backend.models.knowledge.ontology_graph_fact_proposals import (
    GRAPH_FACT_KIND_RELATIONSHIP,
    OntologyGraphFactProposal,
)
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.assets import AssetKind
from backend.modules.lineage.service.traversal import upstream_of
from backend.modules.ontology.entity_survivors import survivor_ids
from backend.modules.ontology.graph_facts.crud import list_graph_fact_proposals
from backend.modules.ontology.read_models.revision_entity_lookup import (
    canonical_endpoint_ids_for_relationship,
)
from backend.modules.ontology.resolution.decision_errors import InvalidResolutionDecisionError
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.modules.search.indexer import dispatch_recent_events
from backend.tests.support.guest_access import owner_role

pytestmark = pytest.mark.unit


def _entity(session: Session, project: Project, name: str) -> Entity:
    e = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        canonical_name=name,
        entity_type="person",
        aliases=[name],
        mention_count=1,
    )
    session.add(e)
    session.flush()
    return e


ARCHIVE_VERB = "asset.archive"


def _merge(session: Session, project: Project, keeper: Entity, victims: list[Entity]) -> None:
    # The resolution worker applies merges as the system.
    with principal_scope(None), owner_role(session):
        merge_entity_batch(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            keeper_entity_id=keeper.id,
            duplicate_entity_ids=[victim.id for victim in victims],
            actor_id=None,
            canonical_name=None,
            note="same entity",
        )
    session.flush()
    session.expire_all()


def _archive_events(session: Session) -> list[DomainEvent]:
    return list(
        session.scalars(select(DomainEvent).where(col(DomainEvent.verb) == ARCHIVE_VERB)).all()
    )


class TestMergeEmitsRetirementEvents:
    def test_merge_preserves_all_temporal_classifications(
        self, db_session: Session, project: Project
    ) -> None:
        keeper = _entity(db_session, project, "Keeper")
        victim = _entity(db_session, project, "Victim")
        keeper.properties = {
            "_tabular": {"mapping_id": "keeper", "time_series_properties": ["count"]},
            "count": 10,
        }
        victim.properties = {
            "_tabular": {"mapping_id": "victim", "time_series_properties": ["rate", "count"]},
            "rate": 0.5,
            "identifier": "ABC",
        }
        _merge(db_session, project, keeper, [victim])
        db_session.commit()
        merged = db_session.get(Entity, keeper.id)
        assert merged is not None
        assert merged.properties == {
            "_tabular": {
                "mapping_id": "keeper",
                "time_series_properties": ["count", "rate"],
            },
            "count": 10,
            "rate": 0.5,
            "identifier": "ABC",
        }

    def test_merge_keeps_tabular_contributions_and_identifier_claims_reachable_from_the_keeper(
        self, db_session: Session, project: Project
    ) -> None:
        keeper = _entity(db_session, project, "Keeper")
        victim = _entity(db_session, project, "Victim")
        table = DataTable(
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name="Facilities",
            pg_table_name=f"merge_lineage_{uuid.uuid4().hex}",
        )
        namespace = IdentityNamespace(
            tenant_id=project.tenant_id,
            name=f"license_{uuid.uuid4().hex}",
            display_name="License",
        )
        db_session.add_all([table, namespace])
        db_session.flush()
        mapping = TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            name="Facility mapping",
            schema_fingerprint="a" * 64,
        )
        db_session.add(mapping)
        db_session.flush()
        run = TabularOntologyMaterializationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint="a" * 64,
        )
        db_session.add(run)
        db_session.flush()
        contribution = EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_id=victim.id,
            row_key="facility-1",
            source_columns={"license_number": "ABC-1"},
            identity_values={"license_number": "ABC-1"},
        )
        db_session.add(contribution)
        db_session.flush()
        claim = EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=victim.id,
            entity_type_name=victim.entity_type,
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value="ABC-1",
            normalized_value="abc-1",
            entity_tabular_contribution_id=contribution.id,
        )
        db_session.add(claim)
        db_session.flush()

        _merge(db_session, project, keeper, [victim])
        db_session.commit()

        db_session.refresh(contribution)
        db_session.refresh(claim)
        # Lineage stays on the retired entity that carried it, linked to each
        # other, and the retired entity still answers to the keeper.
        assert contribution.entity_id == victim.id
        assert claim.entity_id == victim.id
        assert claim.entity_tabular_contribution_id == contribution.id
        assert survivor_ids(db_session, project_id=project.id, entity_ids=[victim.id]) == {
            victim.id: keeper.id
        }

    def test_single_victim_emits_one_archive_event(
        self, db_session: Session, project: Project
    ) -> None:
        keeper = _entity(db_session, project, "Mark Millbrook")
        victim = _entity(db_session, project, "Mark Millbrook")
        victim_id = victim.id

        _merge(db_session, project, keeper, [victim])
        db_session.commit()

        events = _archive_events(db_session)
        assert len(events) == 1
        ev = events[0]
        assert ev.asset_kind == "entity"
        assert ev.asset_id == victim_id
        assert ev.project_id == project.id
        assert ev.payload["survivor_id"] == str(keeper.id)
        assert ev.payload["entity_name"] == "Mark Millbrook"
        assert ev.payload["reason"] == "dedup_merge"
        retired = db_session.get(Entity, victim_id)
        assert retired is not None and retired.archived_at is not None

    def test_multiple_victims_emit_one_archive_event_each(
        self, db_session: Session, project: Project
    ) -> None:
        keeper = _entity(db_session, project, "Mark Millbrook")
        victims = [
            _entity(db_session, project, "Mark Millbrook"),
            _entity(db_session, project, "Mark Millbrook"),
            _entity(db_session, project, "Mark Millbrook"),
            _entity(db_session, project, "Mark Millbrook"),
        ]
        victim_ids = {v.id for v in victims}

        _merge(db_session, project, keeper, victims)
        db_session.commit()

        events = _archive_events(db_session)
        assert len(events) == 4
        assert {ev.asset_id for ev in events} == victim_ids
        for ev in events:
            assert ev.payload["survivor_id"] == str(keeper.id)

    def test_search_indexer_reindexes_the_retired_entity_as_archived(
        self, db_session: Session, project: Project
    ) -> None:
        """The consumer that motivated the event: the indexer rebuilds a document
        only for an asset an event names, so the retired duplicate must be
        rebuilt carrying ``archived_at`` rather than linger as a live hit."""
        keeper = _entity(db_session, project, "Mark Millbrook")
        victim = _entity(db_session, project, "Mark Millbrook")
        victim_id = victim.id
        _merge(db_session, project, keeper, [victim])
        db_session.commit()

        class RecordingClient:
            def __init__(self) -> None:
                self.indexed: dict[str, dict] = {}

            def index(self, *, index: str, id: str, body: dict, refresh: bool) -> None:
                self.indexed[id] = body

            def delete(self, **_: object) -> None:
                raise AssertionError("a retired entity is archived, not deleted from search")

        client = RecordingClient()
        result = dispatch_recent_events(db_session, client, lookback=timedelta(hours=1))

        assert result.failed == 0
        # The survivor absorbed the duplicate's profile, so it is rebuilt as well.
        assert set(client.indexed) == {
            branch_owned_physical_id(str(victim_id)),
            branch_owned_physical_id(str(keeper.id)),
        }
        assert client.indexed[branch_owned_physical_id(str(keeper.id))]["archived_at"] is None
        assert client.indexed[branch_owned_physical_id(str(victim_id))]["archived_at"] is not None

    def test_keeper_in_victim_list_is_refused_and_emits_nothing(
        self, db_session: Session, project: Project
    ) -> None:
        """A caller that lists the keeper among the duplicates is refused before
        anything is archived or announced, otherwise the indexer would archive
        the keeper doc right after indexing it."""
        keeper = _entity(db_session, project, "Mark Millbrook")
        real_victim = _entity(db_session, project, "Mark Millbrook")

        with pytest.raises(InvalidResolutionDecisionError, match="keeper cannot also be"):
            _merge(db_session, project, keeper, [keeper, real_victim])

        assert _archive_events(db_session) == []
        assert keeper.archived_at is None and real_victim.archived_at is None

    def test_rollback_rolls_back_events(self, db_session: Session, project: Project) -> None:
        """Events are persisted via ``publish_and_persist`` into the caller's
        session. A rollback must take them with it so no phantom archive
        reaches the indexer when the merge is abandoned."""
        keeper = _entity(db_session, project, "Mark Millbrook")
        victim = _entity(db_session, project, "Mark Millbrook")
        victim_id = victim.id
        db_session.commit()

        _merge(db_session, project, keeper, [victim])
        assert len(_archive_events(db_session)) == 1
        db_session.rollback()

        assert _archive_events(db_session) == []
        retired = db_session.get(Entity, victim_id)
        assert retired is not None and retired.archived_at is None

    def test_merge_keeps_victim_lineage_edges_and_the_keeper_reads_them(
        self, db_session: Session, project: Project
    ) -> None:
        keeper = _entity(db_session, project, "Delia J. Garrow")
        victim = _entity(db_session, project, "Delia J. Garrow")
        keeper_doc_id = uuid.uuid4()
        victim_doc_id = uuid.uuid4()
        db_session.add_all(
            [
                AssetEdge(
                    tenant_id=project.tenant_id,
                    upstream_kind=AssetKind.DOCUMENT.value,
                    upstream_id=keeper_doc_id,
                    downstream_kind=AssetKind.ENTITY.value,
                    downstream_id=keeper.id,
                    edge_type="produces",
                    edge_metadata={
                        "output_assets": [{"kind": AssetKind.ENTITY.value, "id": str(keeper.id)}]
                    },
                ),
                AssetEdge(
                    tenant_id=project.tenant_id,
                    upstream_kind=AssetKind.DOCUMENT.value,
                    upstream_id=victim_doc_id,
                    downstream_kind=AssetKind.ENTITY.value,
                    downstream_id=victim.id,
                    edge_type="produces",
                    edge_metadata={
                        "output_assets": [{"kind": AssetKind.ENTITY.value, "id": str(victim.id)}]
                    },
                ),
            ]
        )
        with owner_role(db_session):
            db_session.flush()
        victim_id = victim.id

        _merge(db_session, project, keeper, [victim])
        db_session.commit()

        # The victim's evidence edge stays on the victim (nothing is rewritten)
        # and the keeper's lineage read follows membership to include it.
        with owner_role(db_session):
            stored = list(
                db_session.scalars(
                    select(AssetEdge).where(col(AssetEdge.downstream_id) == victim_id)
                ).all()
            )
        assert [edge.upstream_id for edge in stored] == [victim_doc_id]
        with owner_role(db_session):
            edges = upstream_of(
                db_session,
                asset_kind=AssetKind.ENTITY,
                asset_id=keeper.id,
                tenant_id=project.tenant_id,
            )
        assert {edge.upstream_id for edge in edges} == {keeper_doc_id, victim_doc_id}
        assert {edge.downstream_id for edge in edges} == {keeper.id}
        assert survivor_ids(db_session, project_id=project.id, entity_ids=[victim_id]) == {
            victim_id: keeper.id
        }

    def test_merge_keeps_matching_victim_lineage_edges_without_inventing_new_evidence(
        self, db_session: Session, project: Project
    ) -> None:
        keeper = _entity(db_session, project, "Delia J. Garrow")
        victim = _entity(db_session, project, "Delia J. Garrow")
        doc_id = uuid.uuid4()
        db_session.add_all(
            [
                AssetEdge(
                    tenant_id=project.tenant_id,
                    upstream_kind=AssetKind.DOCUMENT.value,
                    upstream_id=doc_id,
                    downstream_kind=AssetKind.ENTITY.value,
                    downstream_id=keeper.id,
                    edge_type="produces",
                ),
                AssetEdge(
                    tenant_id=project.tenant_id,
                    upstream_kind=AssetKind.DOCUMENT.value,
                    upstream_id=doc_id,
                    downstream_kind=AssetKind.ENTITY.value,
                    downstream_id=victim.id,
                    edge_type="produces",
                ),
            ]
        )
        with owner_role(db_session):
            db_session.flush()

        _merge(db_session, project, keeper, [victim])
        db_session.commit()

        with owner_role(db_session):
            edges = upstream_of(
                db_session,
                asset_kind=AssetKind.ENTITY,
                asset_id=keeper.id,
                tenant_id=project.tenant_id,
            )
        assert {edge.upstream_id for edge in edges} == {doc_id}
        assert {edge.downstream_id for edge in edges} == {keeper.id}
        with owner_role(db_session):
            stored = list(
                db_session.scalars(
                    select(AssetEdge).where(col(AssetEdge.upstream_id) == doc_id)
                ).all()
            )
        assert {edge.downstream_id for edge in stored} == {keeper.id, victim.id}

    def test_merge_keeps_duplicate_relationship_dependents_and_resolves_them_to_the_keeper(
        self, db_session: Session, project: Project
    ) -> None:
        keeper = _entity(db_session, project, "Robert Bosch LLC")
        victim = _entity(db_session, project, "Robert Bosch LLC")
        case = _entity(db_session, project, "15-MD-2672-CRB")
        db_session.add(
            RelationshipTypeDefinition(
                id=uuid.uuid4(),
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="party_to",
                display_name="Party To",
                from_entity_type="person",
                to_entity_type="person",
                cardinality="many_to_many",
            )
        )
        db_session.flush()
        keeper_rel = EntityRelationship(
            project_id=project.id,
            from_entity_id=keeper.id,
            to_entity_id=case.id,
            relationship_type="party_to",
        )
        victim_rel = EntityRelationship(
            project_id=project.id,
            from_entity_id=victim.id,
            to_entity_id=case.id,
            relationship_type="party_to",
        )
        db_session.add_all([keeper_rel, victim_rel])
        db_session.flush()
        contribution = OntologyRelationshipContribution(
            project_id=project.id,
            source_asset_kind=AssetKind.DOCUMENT.value,
            source_asset_id=uuid.uuid4(),
            contribution_key="document:bosch:party_to",
            relationship_type="party_to",
            from_entity_id=victim.id,
            to_entity_id=case.id,
            relationship_id=victim_rel.id,
        )
        proposal = OntologyGraphFactProposal(
            tenant_id=project.tenant_id,
            project_id=project.id,
            proposal_key="proposal:bosch:party_to",
            fact_kind=GRAPH_FACT_KIND_RELATIONSHIP,
            title="Bosch party to MDL",
            from_entity_id=victim.id,
            to_entity_id=case.id,
            relationship_type="party_to",
            relationship_id=victim_rel.id,
        )
        db_session.add_all([contribution, proposal])
        db_session.flush()

        _merge(db_session, project, keeper, [victim])
        db_session.commit()

        # Both relationships stay stored with the endpoints they were written
        # with; reads resolve the victim's endpoint to the keeper, and the
        # proposal about the victim is listed for the keeper.
        stored = {row.id: row for row in db_session.scalars(select(EntityRelationship)).all()}
        assert set(stored) == {keeper_rel.id, victim_rel.id}
        assert canonical_endpoint_ids_for_relationship(db_session, stored[victim_rel.id]) == (
            keeper.id,
            case.id,
        )
        db_session.refresh(contribution)
        db_session.refresh(proposal)
        assert contribution.relationship_id == victim_rel.id
        assert contribution.from_entity_id == victim.id
        assert proposal.relationship_id == victim_rel.id
        listed = list_graph_fact_proposals(
            db_session, tenant_id=project.tenant_id, project_id=project.id, entity_id=keeper.id
        )
        assert [row.id for row in listed] == [proposal.id]

    def test_merge_invalidates_network_projection_cache(
        self, db_session: Session, project: Project
    ) -> None:
        keeper = _entity(db_session, project, "Robert Bosch LLC")
        victim = _entity(db_session, project, "Robert Bosch LLC")
        projection = NetworkGraphProjection(
            tenant_id=project.tenant_id,
            project_id=project.id,
            graph_signature="stale",
            layout_algorithm="test",
        )
        db_session.add(projection)
        db_session.flush()

        _merge(db_session, project, keeper, [victim])
        db_session.commit()

        persisted = db_session.get(NetworkGraphProjection, projection.id)
        assert persisted is not None
        assert persisted.metadata_json["active_entity_graph_revision_id"] == "__invalidated__"
        assert persisted.metadata_json["network_projection_invalidated_at"]
