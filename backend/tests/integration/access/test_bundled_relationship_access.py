"""Bundled tabular relationships are first-class access records.

An aggregate tabular mapping stores relationships as bundle slots, not
``entity_relationships`` rows. They must be classified, traversed and read
with exactly the semantics of physical edges, through the database policies.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.logical_relationships import network_relationships_sql
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.project_branches import ProjectBranch
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.read_models.relationship_hydration import (
    relationship_evidence_by_id,
)
from backend.modules.ontology.read_models.revision_relationship_rows import (
    canonical_relationship_rows_for_project,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    append_relationship_bundle_observation,
    new_relationship_bundle_value,
)
from backend.modules.permissions.data_access.branch_records import entity_relations
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    ClassificationScope,
    ConstantValues,
    FieldValues,
    RecordSelector,
    RelatedValues,
    RelationshipStep,
)
from backend.tests.integration.access.test_access_rules_engine import (
    _actor,
    _athlete,
    _authorized_input,
    _classification,
    _direct_grant,
    _review_rule_inputs,
    _run,
)
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

SIGNED_BY = "signed_by"


class Source:
    """One aggregate mapping whose bundles are exposed (source rows published)."""

    def __init__(self, session: Session, f: AccessFixture) -> None:
        table = DataTable(
            tenant_id=f.tenant,
            project_id=f.project,
            display_name="Contracts",
            pg_table_name=f"bundled_access_{uuid.uuid4().hex}",
            source_path="test://bundled-access",
            source_filename="contracts.csv",
            columns=[{"name": "contract", "type": "TEXT"}],
            row_count=1,
        )
        session.add(table)
        session.flush()
        mapping = TabularOntologyMapping(
            tenant_id=f.tenant,
            project_id=f.project,
            datatable_id=table.id,
            version=1,
            status="active",
            name="Contracts",
            schema_fingerprint=schema_fingerprint(table),
            mapping_config={
                "entity_type": "contract",
                "identity_columns": ["contract"],
                "relationship_mappings": [{"relationship_type": SIGNED_BY}],
            },
        )
        session.add(mapping)
        session.flush()
        run = TabularOntologyMaterializationRun(
            tenant_id=f.tenant,
            project_id=f.project,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint=mapping.schema_fingerprint,
            status="completed",
        )
        session.add(run)
        session.flush()
        self.f = f
        self.table, self.mapping, self.run = table, mapping, run
        self.projections: dict[uuid.UUID | None, uuid.UUID] = {}

    def _projection(self, session: Session, branch: uuid.UUID | None) -> uuid.UUID:
        if branch not in self.projections:
            with selected_branch_scope(branch):
                projection = OntologyProjectionRun(
                    tenant_id=self.f.tenant,
                    project_id=self.f.project,
                    project_branch_id=branch,
                    source_asset_kind="datatable",
                    source_asset_id=self.table.id,
                    projector_id="tabular_relationship_join",
                    write_scope="test",
                    status="completed",
                )
                session.add(projection)
                session.flush()
            self.projections[branch] = projection.id
        return self.projections[branch]

    def bundle(
        self,
        session: Session,
        source: uuid.UUID,
        targets: list[tuple[uuid.UUID, uuid.UUID]],
        *,
        branch: uuid.UUID | None = None,
    ) -> str:
        """Publish one source row observing ``(relationship_id, target)`` slots."""
        row_key = f"row-{uuid.uuid4().hex}"
        projection = self._projection(session, branch)
        with selected_branch_scope(branch):
            session.add(
                EntityTabularContribution(
                    tenant_id=self.f.tenant,
                    project_id=self.f.project,
                    project_branch_id=branch,
                    datatable_id=self.table.id,
                    mapping_id=self.mapping.id,
                    materialization_run_id=self.run.id,
                    entity_id=source,
                    row_key=row_key,
                    projection_run_id=projection,
                    source_asset_kind="datatable",
                    source_asset_id=self.table.id,
                )
            )
            value = new_relationship_bundle_value(
                tenant_id=self.f.tenant,
                project_id=self.f.project,
                project_branch_id=branch,
                mapping_id=self.mapping.id,
                projection_run_id=projection,
                relationship_projection_run_id=projection,
                source_entity_id=source,
                row_key=row_key,
            )
            for relationship_id, target in targets:
                append_relationship_bundle_observation(
                    value,
                    relationship_id=relationship_id,
                    target_entity_id=target,
                    evidence_id=uuid.uuid4(),
                    mapping_ordinal=0,
                    valid_from=None,
                    valid_to=None,
                )
            session.add(TabularRelationshipBundle(**value))
            session.flush()
        return row_key


def _entity(f: AccessFixture, kind: str, name: str) -> Entity:
    return Entity(project_id=f.project, tenant_id=f.tenant, entity_type=kind, canonical_name=name)


def _signed_by_rule(f: AccessFixture) -> ClassificationRule:
    """A contract gets the athlete scope of the athlete it is signed by."""
    return ClassificationRule(
        selector=RecordSelector(
            asset_kinds=frozenset({AssetKind.ENTITY}), entity_types=frozenset({"contract"})
        ),
        scopes=(
            ClassificationScope(
                dimension_id=f.dimension,
                values=RelatedValues(
                    path=(RelationshipStep(relationship_type=SIGNED_BY, direction="outgoing"),),
                    value=FieldValues(path=("properties", "athlete_id")),
                ),
            ),
        ),
    )


def _names(engine, f: AccessFixture, entity_type: str) -> set[str]:
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        return set(
            session.scalars(
                text("SELECT canonical_name FROM entities WHERE project_id=:p AND entity_type=:t"),
                {"p": f.project, "t": entity_type},
            )
        )


def _network_edges(engine, f: AccessFixture) -> set[tuple[uuid.UUID, uuid.UUID]]:
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        rows = session.execute(
            text(network_relationships_sql()),
            {"project_id": f.project, "tenant_id": f.tenant, "current_project_branch_id": None},
        ).mappings()
        return {(row["from_entity_id"], row["to_entity_id"]) for row in rows}


def _api_edges(engine, f: AccessFixture) -> set[tuple[uuid.UUID, uuid.UUID]]:
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        rows = canonical_relationship_rows_for_project(
            session, project_id=f.project, tenant_id=f.tenant, limit=1000
        )
        return {(row.canonical_from_entity_id, row.canonical_to_entity_id) for row in rows}


def _view_edges(engine, f: AccessFixture) -> set[tuple[uuid.UUID, uuid.UUID]]:
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        return {
            (row[0], row[1])
            for row in session.execute(
                text(
                    "SELECT from_entity_id, to_entity_id FROM ontology_relationship_edges "
                    "WHERE project_id=:p"
                ),
                {"p": f.project},
            )
        }


def _athletes(session: Session, f: AccessFixture) -> tuple[Entity, Entity]:
    first, second = _athlete(f, "first"), _athlete(f, "second")
    first.properties = {"athlete_id": "first"}
    second.properties = {"athlete_id": "second"}
    session.add_all([first, second])
    session.flush()
    return first, second


def _athlete_rules(session: Session, f: AccessFixture) -> None:
    rule = create_rule(session, f.project, _actor(f), name="Athletes", rule=_classification(f))
    _review_rule_inputs(session, f, rule.id)
    create_rule(session, f.project, _actor(f), name="First", rule=_direct_grant(f, "first"))


def _signed(
    session: Session, f: AccessFixture, source: Source | None, contract, athlete
) -> uuid.UUID:
    relationship_id = uuid.uuid4()
    if source is None:
        session.add(
            EntityRelationship(
                id=relationship_id,
                project_id=f.project,
                tenant_id=f.tenant,
                from_entity_id=contract.id,
                to_entity_id=athlete.id,
                relationship_type=SIGNED_BY,
            )
        )
        session.flush()
    else:
        source.bundle(session, contract.id, [(relationship_id, athlete.id)])
    return relationship_id


@pytest.mark.parametrize("bundled", [False, True], ids=["physical", "bundled"])
def test_signed_by_contract_takes_the_athlete_scope(engine, owner_engine, access_fixture, bundled):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        first, second = _athletes(session, f)
        mine, theirs = _entity(f, "contract", "Mine"), _entity(f, "contract", "Theirs")
        session.add_all([mine, theirs])
        session.flush()
        source = Source(session, f) if bundled else None
        _signed(session, f, source, mine, first)
        _signed(session, f, source, theirs, second)
        session.commit()
    _run(owner_engine)
    assert _names(engine, f, "contract") == {"Mine", "Theirs"}
    with Session(owner_engine, expire_on_commit=False) as session:
        _athlete_rules(session, f)
        rule = create_rule(session, f.project, _actor(f), name="Signed by", rule=_signed_by_rule(f))
        _review_rule_inputs(session, f, rule.id)
        session.commit()
    _run(owner_engine)
    assert _names(engine, f, "athlete") == {"Athlete first"}
    assert _names(engine, f, "contract") == {"Mine"}


def _resign(session, f: AccessFixture, source: Source | None, contract, athlete, previous):
    """Replace the contract's signature with an authorized relationship edit."""
    replacement = uuid.uuid4()
    with (
        _authorized_input(session, f, "relationship", previous),
        _authorized_input(session, f, "relationship", replacement),
    ):
        if source is None:
            session.execute(text("DELETE FROM entity_relationships WHERE id=:id"), {"id": previous})
            session.add(
                EntityRelationship(
                    id=replacement,
                    project_id=f.project,
                    tenant_id=f.tenant,
                    from_entity_id=contract.id,
                    to_entity_id=athlete.id,
                    relationship_type=SIGNED_BY,
                )
            )
            session.flush()
        else:
            session.execute(
                text(
                    "DELETE FROM tabular_relationship_bundles WHERE project_id=:p "
                    "AND relationship_ids @> ARRAY[CAST(:id AS uuid)]"
                ),
                {"p": f.project, "id": previous},
            )
            source.bundle(session, contract.id, [(replacement, athlete.id)])
    return replacement


@pytest.mark.parametrize("bundled", [False, True], ids=["physical", "bundled"])
def test_rules_reevaluate_when_an_edge_is_added_and_removed(
    engine, owner_engine, access_fixture, bundled
):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        first, second = _athletes(session, f)
        contract = _entity(f, "contract", "Moving")
        session.add(contract)
        session.flush()
        source = Source(session, f) if bundled else None
        signature = _signed(session, f, source, contract, first)
        _athlete_rules(session, f)
        rule = create_rule(session, f.project, _actor(f), name="Signed by", rule=_signed_by_rule(f))
        _review_rule_inputs(session, f, rule.id)
        session.commit()
    _run(owner_engine)
    assert _names(engine, f, "contract") == {"Moving"}
    # Re-signing the contract to the other athlete removes one edge and adds
    # another; both changes reach the rule without any rule edit.
    with Session(owner_engine, expire_on_commit=False) as session:
        signature = _resign(session, f, source, contract, second, signature)
        session.commit()
    _run(owner_engine)
    assert _names(engine, f, "contract") == set()
    with Session(owner_engine, expire_on_commit=False) as session:
        _resign(session, f, source, contract, first, signature)
        session.commit()
    _run(owner_engine)
    assert _names(engine, f, "contract") == {"Moving"}


def test_bundled_edge_to_a_hidden_endpoint_is_invisible(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        first, second = _athletes(session, f)
        team = _entity(f, "team", "Team")
        session.add(team)
        session.flush()
        source = Source(session, f)
        seen, hidden = uuid.uuid4(), uuid.uuid4()
        source.bundle(session, team.id, [(seen, first.id), (hidden, second.id)])
        # A bundle whose source is hidden is hidden as a row.
        source.bundle(session, second.id, [(uuid.uuid4(), team.id)])
        _athlete_rules(session, f)
        session.commit()
    _run(owner_engine)
    expected = {(team.id, first.id)}
    assert _network_edges(engine, f) == expected
    assert _api_edges(engine, f) == expected
    assert _view_edges(engine, f) == expected
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        sources = set(
            session.scalars(
                text(
                    "SELECT source_entity_id FROM tabular_relationship_bundles WHERE project_id=:p"
                ),
                {"p": f.project},
            )
        )
    assert sources == {team.id}
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        view_evidence = set(
            session.scalars(
                text(
                    "SELECT relationship_id FROM ontology_relationship_evidence WHERE project_id=:p"
                ),
                {"p": f.project},
            )
        )
        hydrated = relationship_evidence_by_id(
            session,
            [
                EntityRelationship.model_construct(
                    id=identifier, project_id=f.project, tenant_id=f.tenant
                )
                for identifier in (seen, hidden)
            ],
        )
    assert view_evidence == {seen}
    assert {identifier for identifier, rows in hydrated.items() if rows} == {seen}


def test_relationship_level_restriction_hides_a_bundled_edge(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        first, _ = _athletes(session, f)
        team = _entity(f, "team", "Team")
        session.add(team)
        session.flush()
        source = Source(session, f)
        source.bundle(session, team.id, [(uuid.uuid4(), first.id)])
        _athlete_rules(session, f)
        session.commit()
    _run(owner_engine)
    assert _network_edges(engine, f) == {(team.id, first.id)}
    with Session(owner_engine, expire_on_commit=False) as session:
        create_rule(
            session,
            f.project,
            _actor(f),
            name="Signed relationships are second's",
            rule=ClassificationRule(
                selector=RecordSelector(
                    asset_kinds=frozenset({AssetKind.RELATIONSHIP}),
                    entity_types=frozenset({SIGNED_BY}),
                ),
                scopes=(
                    ClassificationScope(
                        dimension_id=f.dimension, values=ConstantValues(values=("second",))
                    ),
                ),
            ),
        )
        session.commit()
    _run(owner_engine)
    # Both endpoints stay readable; only the relationship is restricted.
    assert _names(engine, f, "team") == {"Team"}
    assert _names(engine, f, "athlete") == {"Athlete first"}
    assert _network_edges(engine, f) == set()
    assert _api_edges(engine, f) == set()
    assert _view_edges(engine, f) == set()


def test_branch_only_bundled_edge_is_seen_in_its_branch(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        first, _ = _athletes(session, f)
        contract = _entity(f, "contract", "Branch contract")
        session.add(contract)
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Draft")
        session.add(branch)
        session.flush()
        source = Source(session, f)
        source.bundle(session, contract.id, [(uuid.uuid4(), first.id)], branch=branch.id)
        session.commit()
        step = RelationshipStep(relationship_type=SIGNED_BY, direction="outgoing")
        with selected_branch_scope(None):
            assert entity_relations(session, f.project, step, [contract.id]) == []
        with selected_branch_scope(branch.id):
            found = entity_relations(session, f.project, step, [contract.id])
        assert [(origin, record["id"]) for origin, record, _ in found] == [
            (contract.id, str(first.id))
        ]
        branch_id = branch.id
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        main = session.execute(
            text(network_relationships_sql()),
            {"project_id": f.project, "tenant_id": f.tenant, "current_project_branch_id": None},
        ).all()
        drafted = session.execute(
            text(network_relationships_sql()),
            {
                "project_id": f.project,
                "tenant_id": f.tenant,
                "current_project_branch_id": branch_id,
            },
        ).all()
    assert main == []
    assert len(drafted) == 1


def test_projection_edges_of_bundled_relationships_carry_their_requirement(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        first, second = _athletes(session, f)
        team = _entity(f, "team", "Team")
        session.add(team)
        session.flush()
        source = Source(session, f)
        hidden = uuid.uuid4()
        source.bundle(session, team.id, [(hidden, second.id)])
        _athlete_rules(session, f)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine, expire_on_commit=False) as session:
        requirement = session.scalar(
            text("SELECT lodge_bundled_relationship_requirement(:p, :r)"),
            {"p": f.project, "r": hidden},
        )
        athlete_tuple = session.scalar(
            text("SELECT access_tuple_id FROM entities WHERE id=:id"), {"id": second.id}
        )
        stamped = session.scalar(
            text(
                "SELECT access_tuple_ids[1] FROM tabular_relationship_bundles WHERE project_id=:p"
            ),
            {"p": f.project},
        )
    assert athlete_tuple is not None
    assert requirement == athlete_tuple == stamped


def test_bundled_relationship_requirement_is_not_a_cross_tenant_oracle(
    engine, owner_engine, access_fixture
):
    from sqlalchemy.exc import DBAPIError

    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        first, second = _athletes(session, f)
        team = _entity(f, "team", "Team")
        session.add(team)
        session.flush()
        bundled = uuid.uuid4()
        Source(session, f).bundle(session, team.id, [(bundled, second.id)])
        session.commit()
    _run(owner_engine)
    probe = text("SELECT lodge_bundled_relationship_requirement(:p, :r)")
    with tenant_scope(uuid.uuid4()), principal_scope(f.principal), Session(engine) as session:
        with pytest.raises(DBAPIError, match="unavailable access parent"):
            session.execute(probe, {"p": f.project, "r": bundled})
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        session.execute(probe, {"p": f.project, "r": bundled})
