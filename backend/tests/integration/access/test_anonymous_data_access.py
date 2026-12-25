"""An unstamped runtime connection cannot read even unclassified project data."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize(
    "kind,identifier",
    [(None, None), ("user", ""), ("", "reader"), ("system", "reader"), ("user", "  ")],
)
def test_open_records_and_search_identifiers_require_an_explicit_principal(
    engine, owner_engine, access_fixture: AccessFixture, kind, identifier
):
    f = access_fixture
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="Person",
            canonical_name="Anonymous boundary probe",
        )
        session.add(entity)
        session.flush()
        session.add(
            OntologyPropertyValue(
                project_id=f.project,
                tenant_id=f.tenant,
                target_kind="entity",
                entity_id=entity.id,
                property_name="metric",
                raw_text="10",
                value_number=10,
            )
        )
        session.add(
            AssetEdge(
                tenant_id=f.tenant,
                upstream_kind="entity",
                upstream_id=entity.id,
                downstream_kind="entity",
                downstream_id=entity.id,
                edge_type="produces",
            )
        )
        entity_id = entity.id
        session.commit()
    queries = [
        ("SELECT id FROM entities WHERE project_id = %s", (str(f.project),)),
        ("SELECT id FROM ontology_property_values WHERE project_id = %s", (str(f.project),)),
        (
            "SELECT id FROM asset_edges WHERE upstream_id = %s",
            (str(entity_id),),
        ),
        (
            "SELECT lodge_entity_search_candidate_ids(%s, '%%boundary%%')",
            (str(f.project),),
        ),
        (
            "SELECT lodge_property_value_candidate_ids(%s, 'metric', 'value_number', "
            "'eq', '[10]'::jsonb)",
            (str(f.project),),
        ),
    ]
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.execute(
            text("SELECT id FROM entities WHERE project_id = :p"), {"p": f.project}
        ).all()
    with tenant_scope(f.tenant), principal_scope(None):
        raw = engine.raw_connection()
        try:
            with raw.cursor() as cursor:
                cursor.execute(
                    "SELECT set_config('lodge.tenant_id', %s, true), "
                    "set_config('lodge.principal_kind', %s, true), "
                    "set_config('lodge.principal_id', %s, true)",
                    (str(f.tenant), kind or "", identifier or ""),
                )
                for query, params in queries:
                    cursor.execute(query, params)
                    assert not cursor.fetchall(), query
                cursor.execute("SELECT lodge_project_unrestricted_access(%s)", (str(f.project),))
                assert cursor.fetchone() == (False,)
        finally:
            raw.rollback()
            raw.close()


def test_unstamped_runtime_cannot_create_unclassified_records(
    engine, access_fixture: AccessFixture
):
    f = access_fixture
    with tenant_scope(f.tenant), principal_scope(None), Session(engine) as session:
        session.add(
            Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="Person",
                canonical_name="Unstamped write",
            )
        )
        with pytest.raises(DBAPIError, match="row-level security"):
            session.flush()
