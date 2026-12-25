"""A tenant-shared access floor can protect a relationship and its indexed values."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.project_read_world import add_user

pytestmark = pytest.mark.integration


def test_foreign_tuple_restricts_home_relationship_and_child(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as owner:
        stranger_id = uuid.uuid4()
        add_user(owner.connection(), stranger_id, f.tenant)
        target = Project(
            name="Foreign floor source",
            owner_id=uuid.UUID(f.principal.principal_id),
            tenant_id=f.tenant,
        )
        owner.add(target)
        owner.flush()
        target_project = target.id
        dimension, marking = uuid.uuid4(), uuid.uuid4()
        owner.execute(
            text(
                "INSERT INTO access_dimensions(id,tenant_id,project_id,kind,key,name) "
                "VALUES(:id,:tenant,:project,'marking','sensitivity','Sensitivity')"
            ),
            {"id": dimension, "tenant": f.tenant, "project": target_project},
        )
        owner.execute(
            text(
                "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,name) "
                "VALUES(:id,:tenant,:project,:dimension,'private','Private')"
            ),
            {"id": marking, "tenant": f.tenant, "project": target_project, "dimension": dimension},
        )
        source = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name="Source"
        )
        foreign = Entity(
            project_id=target_project,
            tenant_id=f.tenant,
            entity_type="person",
            canonical_name="Target",
        )
        owner.add(source)
        owner.add(foreign)
        owner.flush()
        source_id = source.id
        foreign_id = foreign.id
        run = OntologyProjectionRun(
            project_id=f.project,
            tenant_id=f.tenant,
            source_asset_kind="entity",
            source_asset_id=source.id,
            trigger_kind="manual_relationship_create",
            projector_id="test:manual",
            write_scope=f"manual:{source.id}:{foreign.id}",
            metadata_json={"from_entity_id": str(source.id), "to_entity_id": str(foreign.id)},
        )
        owner.add(run)
        foreign_source_run = OntologyProjectionRun(
            project_id=f.project,
            tenant_id=f.tenant,
            source_asset_kind="entity",
            source_asset_id=foreign.id,
            trigger_kind="manual_relationship_create",
            projector_id="test:manual",
            write_scope=f"manual:{foreign.id}:{source.id}",
            metadata_json={"from_entity_id": str(foreign.id), "to_entity_id": str(source.id)},
        )
        owner.add(foreign_source_run)
        owner.flush()
        run_id = run.id
        foreign_source_run_id = foreign_source_run.id
        edge = EntityRelationship(
            project_id=f.project,
            tenant_id=f.tenant,
            from_entity_id=source.id,
            to_entity_id=foreign.id,
            relationship_type="matches",
        )
        owner.add(edge)
        owner.flush()
        edge_id = edge.id
        source_tuple = intern_requirements(
            owner, target_project, AccessRequirements(markings=frozenset({marking}))
        )
        owner.execute(
            text("UPDATE entities SET own_access_tuple_id=:tuple WHERE id=:entity"),
            {"tuple": source_tuple, "entity": foreign_id},
        )
        combined = owner.scalar(
            text("SELECT lodge_combine_access_tuples(:project,CAST(:ids AS uuid[]))"),
            {"project": f.project, "ids": [source_tuple]},
        )
        owner.execute(
            text(
                "INSERT INTO access_requirement_contributions(tenant_id,project_id,target_kind,"
                "target_id,source_kind,source_id,tuple_id) "
                "VALUES(:tenant,:project,'relationship',:target,'direct',:source,:tuple)"
            ),
            {
                "tenant": f.tenant,
                "project": f.project,
                "target": edge_id,
                "source": uuid.uuid4(),
                "tuple": combined,
            },
        )
        owner.execute(
            text("SELECT lodge_recompute_access_requirement(:project,'relationship',:target)"),
            {"project": f.project, "target": edge_id},
        )
        child = OntologyPropertyValue(
            project_id=f.project,
            tenant_id=f.tenant,
            target_kind="relationship",
            relationship_id=edge_id,
            property_name="evidence",
            raw_text="restricted",
            value_text="restricted",
        )
        owner.add(child)
        provenance = OntologyPropertyProvenance(
            project_id=f.project,
            tenant_id=f.tenant,
            target_kind="relationship_property",
            relationship_id=edge_id,
            property_name="evidence",
            value_fingerprint="fingerprint",
            value_type="string",
            source_kind="test",
            source_id=uuid.uuid4(),
        )
        proposal = OntologyGraphFactProposal(
            project_id=f.project,
            tenant_id=f.tenant,
            proposal_key=str(uuid.uuid4()),
            fact_kind="relationship",
            status="proposed",
            title="Proposed link",
            from_entity_id=source.id,
            to_entity_id=foreign.id,
        )
        owner.add(provenance)
        owner.add(proposal)
        contribution = OntologyRelationshipContribution(
            project_id=f.project,
            tenant_id=f.tenant,
            source_asset_kind="document",
            source_asset_id=uuid.uuid4(),
            contribution_key=str(uuid.uuid4()),
            relationship_type="matches",
            from_entity_id=source.id,
            to_entity_id=foreign.id,
            relationship_id=edge_id,
        )
        owner.add(contribution)
        restricted_id = uuid.uuid4()
        owner.execute(
            text(
                "INSERT INTO entity_restricted_properties(id,tenant_id,project_id,"
                "relationship_id,property_name,value,access_tuple_id) "
                "VALUES(:id,:tenant,:project,:edge,'evidence','\"restricted\"',:tuple)"
            ),
            {
                "id": restricted_id,
                "tenant": f.tenant,
                "project": f.project,
                "edge": edge_id,
                "tuple": combined,
            },
        )
        unrelated_proposal = OntologyGraphFactProposal(
            project_id=f.project,
            tenant_id=f.tenant,
            proposal_key=str(uuid.uuid4()),
            fact_kind="relationship",
            status="proposed",
            title="Private proposal",
        )
        owner.add(unrelated_proposal)
        owner.flush()
        child_id = child.id
        provenance_id = provenance.id
        proposal_id = proposal.id
        contribution_id = contribution.id
        unrelated_id = unrelated_proposal.id
        owner.commit()

    def visible():
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as reader:
            return (
                reader.get(EntityRelationship, edge_id) is not None,
                reader.get(OntologyPropertyValue, child_id) is not None,
                reader.get(OntologyPropertyProvenance, provenance_id) is not None,
                reader.get(OntologyGraphFactProposal, proposal_id) is not None,
                reader.get(OntologyRelationshipContribution, contribution_id) is not None,
                reader.scalar(
                    text("SELECT count(*) FROM entity_restricted_properties WHERE id=:id"),
                    {"id": restricted_id},
                )
                == 1,
                child_id
                in reader.execute(
                    text(
                        "SELECT lodge_property_value_candidate_ids(:project, 'evidence', "
                        "'value_text', 'eq', CAST('[\"restricted\"]' AS jsonb), "
                        "'relationship', NULL)"
                    ),
                    {"project": f.project},
                )
                .scalars()
                .all(),
            )

    def run_visible():
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as reader:
            return (
                reader.get(OntologyProjectionRun, run_id) is not None,
                reader.get(OntologyProjectionRun, foreign_source_run_id) is not None,
            )

    try:
        with Session(owner_engine) as owner:
            owner.add(
                OntologyProjectionRun(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    source_asset_kind="entity",
                    source_asset_id=foreign_id,
                    trigger_kind="manual_relationship_create",
                    projector_id="test:manual",
                    write_scope="forged",
                    metadata_json={
                        "from_entity_id": str(source_id),
                        "to_entity_id": str(source_id),
                    },
                )
            )
            with pytest.raises(DBAPIError) as refusal:
                owner.flush()
            assert getattr(refusal.value.orig, "pgcode", None) == "23514"
            owner.rollback()
        with Session(owner_engine) as owner:
            with pytest.raises(DBAPIError) as refusal:
                owner.execute(
                    text(
                        "UPDATE ontology_projection_runs SET metadata_json=jsonb_set("
                        "metadata_json, '{to_entity_id}', to_jsonb(CAST(:id AS text))) "
                        "WHERE id=:run"
                    ),
                    {"id": source_id, "run": run_id},
                )
            assert getattr(refusal.value.orig, "pgcode", None) == "23514"
            owner.rollback()
        with (
            tenant_scope(f.tenant),
            principal_scope(AccessPrincipal("user", str(stranger_id))),
            Session(engine) as reader,
        ):
            assert reader.get(OntologyGraphFactProposal, unrelated_id) is None
            assert (
                not reader.execute(
                    text(
                        "SELECT lodge_property_value_candidate_ids(:project, 'evidence', "
                        "'value_text', 'eq', CAST('[\"restricted\"]' AS jsonb), "
                        "'relationship', NULL)"
                    ),
                    {"project": f.project},
                )
                .scalars()
                .all()
            )
        assert visible() == (False,) * 7
        assert run_visible() == (False, False)
        with Session(owner_engine) as owner:
            replace_principal_grants(
                owner,
                target_project,
                f.principal,
                source_kind="direct",
                source_id=target_project,
                key_ids=[marking],
            )
            owner.commit()
        assert visible() == (True,) * 7
        with Session(owner_engine) as owner:
            owner.execute(
                text(
                    "DELETE FROM principal_readable_projects WHERE project_id=:project "
                    "AND principal_kind='user' AND principal_id=:principal"
                ),
                {"project": target_project, "principal": f.principal.principal_id},
            )
            owner.commit()
        assert visible() == (False,) * 7
        assert run_visible() == (False, False)
        with Session(owner_engine) as owner:
            replace_principal_grants(
                owner, target_project, f.principal, source_kind="direct", source_id=target_project
            )
            owner.commit()
        assert visible() == (False,) * 7
        with owner_engine.begin() as connection:
            connection.execute(
                text("UPDATE ontology_projection_runs SET to_entity_project_id=NULL WHERE id=:id"),
                {"id": run_id},
            )
            assert (
                connection.scalar(
                    text("SELECT to_entity_project_id FROM ontology_projection_runs WHERE id=:id"),
                    {"id": run_id},
                )
                == target_project
            )
            connection.execute(
                text("DELETE FROM entity_relationships WHERE id=:id"), {"id": edge_id}
            )
        assert run_visible() == (False, False)
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM ontology_relationship_contributions WHERE id=:id"),
                {"id": contribution_id},
            )
            connection.execute(
                text("DELETE FROM ontology_graph_fact_proposals WHERE id IN (:a,:b)"),
                {"a": proposal_id, "b": unrelated_id},
            )
            connection.execute(
                text("DELETE FROM ontology_property_values WHERE id=:id"), {"id": child_id}
            )
            connection.execute(
                text(
                    "DELETE FROM access_requirement_contributions "
                    "WHERE target_kind='relationship' AND target_id=:id"
                ),
                {"id": edge_id},
            )
            connection.execute(
                text("DELETE FROM entity_relationships WHERE id=:id"), {"id": edge_id}
            )
            connection.execute(
                text("DELETE FROM ontology_projection_runs WHERE id IN (:a,:b)"),
                {"a": run_id, "b": foreign_source_run_id},
            )
            connection.execute(
                text("DELETE FROM entities WHERE project_id=:p"), {"p": target_project}
            )
            for table in (
                "principal_visible_tuples",
                "access_principal_grants",
                "access_tuples",
                "access_keys",
                "access_dimensions",
            ):
                connection.execute(
                    text(f"DELETE FROM {table} WHERE project_id=:p"), {"p": target_project}
                )
            connection.execute(text("DELETE FROM projects WHERE id=:p"), {"p": target_project})
            connection.execute(text("DELETE FROM users WHERE id=:id"), {"id": stranger_id})
