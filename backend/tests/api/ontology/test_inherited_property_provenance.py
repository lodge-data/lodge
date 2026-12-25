"""Inherited values retain their exact owner's evidence in another branch."""

import uuid

import pytest
from sqlalchemy import update

from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.provenance.properties import (
    record_entity_property_provenance,
    record_relationship_property_provenance,
)
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.project_branches import ProjectBranch
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.tests.api.ontology.test_ontology_property_provenance import (
    _as,
    _entity,
    _projection_envelope,
    _restricted_entity,
    _viewer,
)
from backend.tests.support.guest_access import grant_principal

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("surface", ["records", "sources", "cached", "detail"])
@pytest.mark.parametrize("ordinary", [False, True])
def test_inherited_property_evidence_keeps_owner_scope(
    db_session, admin_client, client, project, surface, ordinary
):
    entity = _entity(db_session, project)
    branches = [
        ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name=f"Evidence {i}")
        for i in range(2)
    ]
    table = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Recorded source",
        pg_table_name=f"evidence_{uuid.uuid4().hex}",
    )
    sibling_table = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Sibling source",
        pg_table_name=f"sibling_{uuid.uuid4().hex}",
    )
    db_session.add_all([*branches, table, sibling_table])
    db_session.flush()
    records = [
        record_entity_property_provenance(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_id=entity.id,
            property_name="risk_score",
            value=83,
            source_kind=AssetKind.DATATABLE,
            source_id=table.id if i < 3 else sibling_table.id,
            source_locator={"row_key": f"row-{i}"},
            source_columns=["risk_score"],
            projection_envelope=_projection_envelope(db_session, project),
        )
        for i in range(4)
    ]
    db_session.flush()
    # Corrupt sibling evidence must not become readable when inherited Main
    # rows are requested. Seed it below the ORM guard to exercise the reader.
    db_session.connection().execute(
        update(OntologyPropertyProvenance)
        .where(OntologyPropertyProvenance.id == records[-1].id)
        .values(project_branch_id=branches[1].id)
    )
    viewer = _viewer(db_session, project) if ordinary else None
    entity_id, branch_id = entity.id, branches[0].id
    expected = {str(row.id) for row in records[:-1]}
    table_id = str(table.id)
    if surface in {"cached", "detail"}:
        db_session.add(
            EntityProfile(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity_id,
                display_name=entity.canonical_name,
                source_fingerprint="inherited",
                provenance_summary={
                    "property_summaries": {
                        "risk_score": {
                            "property_name": "risk_score",
                            "evidence_count": 3,
                            "source_kinds": ["datatable"],
                            "has_conflict": False,
                            "statuses": ["active"],
                            "latest_recorded_at": max(
                                row.created_at for row in records[:-1]
                            ).isoformat(),
                        }
                    }
                },
            )
        )
    db_session.commit()
    reader = _as(client, viewer, project) if ordinary else admin_client
    headers = {"X-Lodge-Branch-Id": str(branch_id)}
    base = f"/api/ontology/entities/{entity_id}"
    if surface == "detail":
        for scope in [{}, headers]:
            response = reader.get(base, headers=scope)
            assert response.status_code == 200, response.text
            assert response.json()["property_provenance"]["risk_score"]["evidence_count"] == 3
        return
    if surface == "sources":
        main = reader.get(base + "/property-sources")
        inherited = reader.get(base + "/property-sources", headers=headers)
        assert main.status_code == inherited.status_code == 200
        assert inherited.json() == main.json()
        assert inherited.json()["properties"]["risk_score"] == [
            {"kind": "datatable", "id": table_id, "name": "Recorded source"}
        ]
        return
    url = base + "/properties/risk_score/provenance"
    for scope in [{}, headers]:
        first = reader.get(url, params={"limit": 2}, headers=scope)
        assert first.status_code == 200, first.text
        page = first.json()
        if surface == "cached":
            assert page["summary"]["evidence_count"] == page["pagination"]["total"] == 3
        assert page["pagination"]["has_more"]
        second = reader.get(
            url, params={"limit": 2, "cursor": page["pagination"]["next_cursor"]}, headers=scope
        )
        assert second.status_code == 200, second.text
        observed = {row["id"] for row in [*page["records"], *second.json()["records"]]}
        assert observed == expected
        assert not second.json()["pagination"]["has_more"]


@pytest.mark.parametrize("ordinary", [False, True])
def test_inherited_relationship_evidence_remains_visible(
    db_session, admin_client, client, project, ordinary
):
    source, target = _entity(db_session, project), _entity(db_session, project)
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="owns",
    )
    branch = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name="Inherited edge"
    )
    db_session.add_all([relationship, branch])
    db_session.flush()
    record = record_relationship_property_provenance(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_id=source.id,
        relationship_id=relationship.id,
        property_name="relationship_type",
        value="owns",
        source_kind=AssetKind.DATATABLE,
        source_id=uuid.uuid4(),
        projection_envelope=_projection_envelope(db_session, project),
    )
    viewer = _viewer(db_session, project) if ordinary else None
    relationship_id, record_id, branch_id = relationship.id, record.id, branch.id
    db_session.commit()
    reader = _as(client, viewer, project) if ordinary else admin_client
    url = f"/api/ontology/relationships/{relationship_id}/properties/relationship_type/provenance"
    for scope in [{}, {"X-Lodge-Branch-Id": str(branch_id)}]:
        response = reader.get(url, headers=scope)
        assert response.status_code == 200, response.text
        assert [row["id"] for row in response.json()["records"]] == [str(record_id)]


def test_inherited_evidence_still_requires_property_clearance(db_session, client, project):
    entity, keys = _restricted_entity(db_session, project)
    viewer = _viewer(db_session, project)
    branch = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name="Protected source"
    )
    db_session.add(branch)
    db_session.flush()
    source_id = uuid.uuid4()
    record = record_entity_property_provenance(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_id=entity.id,
        property_name="risk_score",
        value=83,
        source_kind=AssetKind.DATATABLE,
        source_id=source_id,
        projection_envelope=_projection_envelope(db_session, project),
    )
    entity_id, branch_id, viewer_id, record_id = entity.id, branch.id, viewer.id, record.id
    db_session.add(
        EntityProfile(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity_id,
            display_name=entity.canonical_name,
            source_fingerprint="protected",
            provenance_summary={
                "property_summaries": {
                    "risk_score": {
                        "property_name": "risk_score",
                        "evidence_count": 1,
                        "source_kinds": ["datatable"],
                        "has_conflict": False,
                        "statuses": ["active"],
                        "latest_recorded_at": record.created_at.isoformat(),
                    }
                }
            },
        )
    )
    db_session.commit()
    reader = _as(client, viewer, project)
    base = f"/api/ontology/entities/{entity_id}"
    headers = {"X-Lodge-Branch-Id": str(branch_id)}
    response = reader.get(base + "/properties/risk_score/provenance", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["records"] == []
    assert str(source_id) not in response.text
    response = reader.get(base + "/property-sources", headers=headers)
    assert response.status_code == 200, response.text
    assert "risk_score" not in response.json()["properties"]
    grant_principal(db_session, keys, AccessPrincipal("user", str(viewer_id)), "staff")
    db_session.commit()
    response = reader.get(base + "/properties/risk_score/provenance", headers=headers)
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["records"]] == [str(record_id)]


@pytest.mark.parametrize("kind", ["entity", "relationship"])
def test_branch_owned_value_uses_only_its_own_evidence(db_session, admin_client, project, kind):
    branches = [
        ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name=f"Owned {i}")
        for i in range(2)
    ]
    db_session.add_all(branches)
    db_session.commit()
    branch_id, sibling_id = (branch.id for branch in branches)
    with selected_branch_scope(branch_id):
        entity = _entity(db_session, project)
        values = dict(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_id=entity.id,
            source_kind=AssetKind.DATATABLE,
            source_id=uuid.uuid4(),
            projection_envelope=_projection_envelope(db_session, project),
        )
        if kind == "entity":
            record = record_entity_property_provenance(
                db_session, property_name="risk_score", value=83, **values
            )
            base = f"/api/ontology/entities/{entity.id}"
            paths = [base + "/property-sources", base + "/properties/risk_score/provenance"]
        else:
            target = _entity(db_session, project)
            relationship = EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=entity.id,
                to_entity_id=target.id,
                relationship_type="owns",
            )
            db_session.add(relationship)
            db_session.flush()
            record = record_relationship_property_provenance(
                db_session,
                relationship_id=relationship.id,
                property_name="relationship_type",
                value="owns",
                **values,
            )
            base = f"/api/ontology/relationships/{relationship.id}"
            paths = [base, base + "/properties/relationship_type/provenance"]
        record_id = record.id
        db_session.commit()
    for url in paths:
        response = admin_client.get(url, headers={"X-Lodge-Branch-Id": str(branch_id)})
        assert response.status_code == 200, response.text
        if url.endswith("/provenance"):
            assert [row["id"] for row in response.json()["records"]] == [str(record_id)]
        for scope in [{}, {"X-Lodge-Branch-Id": str(sibling_id)}]:
            response = admin_client.get(url, headers=scope)
            assert response.status_code == 404, response.text
