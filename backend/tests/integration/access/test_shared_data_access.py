"""Lineage and shared aggregates must not reveal a hidden input."""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_facet_summary import OntologyPropertyFacetSummary
from backend.modules.lineage import StalenessStatus, compute_staleness
from backend.modules.ontology.property_values.facet_cache_eligibility import cache_eligible
from backend.modules.permissions.data_access.shared_reads import unrestricted_project_access
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


def test_lineage_and_shared_cache_recheck_input_visibility(
    engine, owner_engine, access_fixture: AccessFixture
):
    f = access_fixture
    source = uuid.uuid4()
    with Session(owner_engine) as session:
        first = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="Person", canonical_name="First"
        )
        second = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="Person", canonical_name="Second"
        )
        session.add_all([first, second])
        session.flush()
        first_id, second_id = first.id, second.id
        now = datetime.now(timezone.utc)
        session.add_all(
            [
                AssetMaterialization(
                    tenant_id=f.tenant, asset_kind="entity", asset_id=asset_id, emitted_at=at
                )
                for asset_id, at in ((first_id, now), (second_id, now - timedelta(hours=1)))
            ]
        )
        edge = AssetEdge(
            tenant_id=f.tenant,
            upstream_kind="entity",
            upstream_id=first.id,
            downstream_kind="entity",
            downstream_id=second.id,
            edge_type="produces",
        )
        session.add(edge)
        session.add(
            OntologyPropertyFacetSummary(
                tenant_id=f.tenant,
                project_id=f.project,
                property_name="score",
                value_type="number",
                policy_scope="public",
                count=2,
                complete=True,
            )
        )
        session.flush()
        edge_id = edge.id
        restricted = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        session.execute(
            text("UPDATE entities SET own_access_tuple_id = :tuple WHERE id = :id"),
            {"tuple": restricted, "id": first_id},
        )
        session.commit()

    def inspect_visible(expected: bool):
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            assert compute_staleness(session, [("entity", second_id)], tenant_id=f.tenant) == {
                ("entity", second_id): StalenessStatus.STALE if expected else StalenessStatus.FRESH
            }
            assert unrestricted_project_access(session, f.project) is expected
            assert (
                bool(
                    session.execute(
                        text("SELECT id FROM asset_edges WHERE id = :id"), {"id": edge_id}
                    ).all()
                )
                is expected
            )
            assert (
                bool(
                    session.execute(
                        text(
                            "SELECT count FROM ontology_property_facet_summary "
                            "WHERE project_id = :p"
                        ),
                        {"p": f.project},
                    ).all()
                )
                is expected
            )
            assert (
                cache_eligible(
                    session,
                    f.project,
                    current_project_branch_id=None,
                )
                is expected
            )

    inspect_visible(False)
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=source,
            key_ids=[f.first],
        )
        session.commit()
    inspect_visible(True)
    with Session(owner_engine) as session:
        replace_principal_grants(
            session, f.project, f.principal, source_kind="direct", source_id=source
        )
        session.commit()
    inspect_visible(False)
