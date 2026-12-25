"""A property value asserted from a document page and a verified quote.

``POST /api/ontology/entities/{id}/properties/{name}/document-evidence`` writes
the value through the governed profile write and, from one verification,
records the value's provenance (source kind ``document`` with page, chunk,
quote and verification result) and a ``quotes_from`` citation. These tests pin:

- a verified quote writes the value, and both read paths return the page,
  chunk, document title and quote;
- a quote that is not on the cited page writes nothing;
- another tenant's caller, or another tenant's document, is not found;
- inside a branch the write lands on the branch copy and Main is untouched;
- a dated value keeps the citation on its observation;
- a quote whose document can no longer be read is withheld on read;
- a citation corrected to another passage no longer carries the old quote;
- an API key needs read:documents as well as write:entities, since a
  refusal tells whether text is on a page.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

import backend.core.auth.tokens as tokens
from backend.core.auth.local import hash_password
from backend.core.ontology.branch_scope import selected_branch_scope, visible_scoped_row_or_none
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.api_keys.service import issue_api_key
from backend.tests.support.document_citation_fixtures import PagedDocument, make_paged_document

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

HQ_QUOTE = "Acme Corp is headquartered in Springfield"
PAGE_3_QUOTE = 'recognised "conflict review"'


def _seed(session: Session, project: Project) -> Entity:
    scoped = {"tenant_id": project.tenant_id, "project_id": project.id}
    session.add(
        EntityTypeDefinition(
            **scoped,
            name="organization",
            display_name="Organization",
            properties=[
                {"name": "headquarters", "type": "string", "temporal": False},
                {"name": "review_note", "type": "string", "temporal": False},
                {"name": "status", "type": "string", "temporal": True},
            ],
        )
    )
    entity = Entity(**scoped, entity_type="organization", canonical_name="Acme Corp")
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def _assert(
    client: TestClient,
    entity_id: uuid.UUID,
    name: str,
    body: dict[str, Any],
    headers: dict[str, str] | None = None,
):
    return client.post(
        f"/api/ontology/entities/{entity_id}/properties/{name}/document-evidence",
        json=body,
        headers=headers or {},
    )


def _body(paged: PagedDocument, **overrides: Any) -> dict[str, Any]:
    return {
        "value": "Springfield",
        "document_id": str(paged.id),
        "page_number": 1,
        "quote": HQ_QUOTE,
        **overrides,
    }


def _provenance_rows(session: Session, project_id: uuid.UUID) -> list[OntologyPropertyProvenance]:
    session.expire_all()
    return list(
        session.exec(
            select(OntologyPropertyProvenance)
            .where(col(OntologyPropertyProvenance.project_id) == project_id)
            .where(col(OntologyPropertyProvenance.source_kind) == "document")
            .execution_options(include_all_project_branches=True)
        ).all()
    )


def _quote_edges(session: Session, document_id: uuid.UUID) -> list[AssetEdge]:
    session.expire_all()
    return list(
        session.exec(
            select(AssetEdge)
            .where(col(AssetEdge.upstream_id) == document_id)
            .where(col(AssetEdge.edge_type) == "quotes_from")
            .execution_options(include_all_project_branches=True)
        ).all()
    )


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens.issue_token_pair(user).access_token}"}


def test_a_verified_quote_writes_the_value_with_its_page_quote_and_chunk(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity = _seed(db_session, project)
    paged = make_paged_document(db_session, project)

    response = _assert(admin_client, entity.id, "headquarters", _body(paged))

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["citation"]["page_number"] == 1
    assert body["citation"]["chunk_id"] == str(paged.chunks[0].id)
    assert body["citation"]["document_title"] == "Board minutes"
    assert body["citation"]["verification"]["status"] == "verified"
    assert body["stored"]["properties"] == ["headquarters"]

    record = admin_client.get(f"/api/ontology/entities/{entity.id}").json()
    assert record["properties"]["headquarters"] == "Springfield"

    [row] = _provenance_rows(db_session, project.id)
    assert row.entity_id == entity.id
    assert row.source_id == paged.id
    assert row.document_id == paged.id
    assert row.document_chunk_id == paged.chunks[0].id
    assert row.quote == HQ_QUOTE
    assert row.quote_verification is not None
    assert row.quote_verification["status"] == "verified"
    assert row.quote_verification["element_ids"] == ["p1-e0"]
    assert row.source_locator is not None
    assert row.source_locator["page_number"] == 1
    assert row.source_locator["start_offset"] == 0
    assert row.source_locator["end_offset"] == len(HQ_QUOTE)

    provenance = admin_client.get(
        f"/api/ontology/entities/{entity.id}/properties/headquarters/provenance"
    )
    assert provenance.status_code == 200, provenance.text
    [evidence] = provenance.json()["records"]
    assert evidence["source"]["kind"] == "document"
    assert evidence["citation"] == {
        "document_id": str(paged.id),
        "document_title": "Board minutes",
        "page_number": 1,
        "chunk_id": str(paged.chunks[0].id),
        "quote": HQ_QUOTE,
        "quote_withheld": False,
        "verification": row.quote_verification,
    }

    citations = admin_client.get(f"/api/assets/entity/{entity.id}/citations")
    assert citations.status_code == 200, citations.text
    [citation] = [c for c in citations.json()["citations"] if c["edge_type"] == "quotes_from"]
    assert citation["other_kind"] == "document"
    assert citation["other_id"] == str(paged.id)
    assert citation["other_name"] == "Board minutes"
    assert citation["quote"] == HQ_QUOTE
    assert citation["quote_withheld"] is False
    assert citation["locator"]["page_number"] == 1
    assert citation["locator"]["chunk_id"] == str(paged.chunks[0].id)
    assert citation["target_locator"] == {"property": "headquarters"}


def test_a_quote_across_a_line_break_resolves_to_the_chunk_holding_its_page(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity = _seed(db_session, project)
    paged = make_paged_document(db_session, project)

    response = _assert(
        admin_client,
        entity.id,
        "review_note",
        _body(paged, value="conflict review", page_number=3, quote=PAGE_3_QUOTE),
    )

    assert response.status_code == 201, response.text
    assert response.json()["citation"]["chunk_id"] == str(paged.chunks[1].id)
    assert response.json()["citation"]["verification"]["hyphenation"] == "joined"


def test_a_quote_that_is_not_on_the_cited_page_writes_nothing(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity = _seed(db_session, project)
    paged = make_paged_document(db_session, project)

    wrong_page = _assert(admin_client, entity.id, "headquarters", _body(paged, page_number=2))
    invented = _assert(
        admin_client,
        entity.id,
        "headquarters",
        _body(paged, quote="Acme Corp is headquartered in Shelbyville"),
    )
    wrong_chunk = _assert(
        admin_client,
        entity.id,
        "headquarters",
        _body(paged, chunk_id=str(paged.chunks[1].id)),
    )

    assert wrong_page.status_code == 422, wrong_page.text
    assert wrong_page.json()["detail"]["verification"]["status"] == "mismatch"
    assert wrong_page.json()["detail"]["verification"]["found_on_pages"] == [1]
    assert invented.status_code == 422, invented.text
    assert invented.json()["detail"]["verification"]["found_on_pages"] == []
    assert wrong_chunk.status_code == 422, wrong_chunk.text
    assert "chunk" in wrong_chunk.json()["detail"]["message"]

    record = admin_client.get(f"/api/ontology/entities/{entity.id}").json()
    assert "headquarters" not in (record.get("properties") or {})
    assert _provenance_rows(db_session, project.id) == []
    assert _quote_edges(db_session, paged.id) == []


def test_the_profile_write_rules_still_apply(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity = _seed(db_session, project)
    paged = make_paged_document(db_session, project)
    first = _assert(admin_client, entity.id, "headquarters", _body(paged))
    assert first.status_code == 201, first.text

    replaced = _assert(
        admin_client,
        entity.id,
        "headquarters",
        _body(paged, value="Acme Corp", quote="Acme Corp"),
    )
    corrected = _assert(
        admin_client,
        entity.id,
        "headquarters",
        _body(paged, value="Acme Corp", quote="Acme Corp", corrects=True),
    )
    undeclared = _assert(admin_client, entity.id, "founded", _body(paged))

    assert replaced.status_code == 422, replaced.text
    assert "corrects" in replaced.json()["detail"]
    assert corrected.status_code == 201, corrected.text
    assert undeclared.status_code == 422, undeclared.text
    assert "'founded' is not declared" in undeclared.json()["detail"]
    assert len(_provenance_rows(db_session, project.id)) == 2


def test_a_dated_value_keeps_its_citation_on_the_observation(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity = _seed(db_session, project)
    paged = make_paged_document(db_session, project)
    dated = {"value": "Headquartered", "valid_from": "2026-03-01T00:00:00Z"}

    response = _assert(admin_client, entity.id, "status", _body(paged, value=dated))
    many = _assert(admin_client, entity.id, "status", _body(paged, value=[dated, dated]))

    assert response.status_code == 201, response.text
    assert len(response.json()["stored"]["timeseries_observations"]) == 1
    db_session.expire_all()
    [observation] = db_session.exec(
        select(EntityTimeSeriesObservation)
        .where(col(EntityTimeSeriesObservation.entity_id) == entity.id)
        .execution_options(include_all_project_branches=True)
    ).all()
    assert observation.value == "Headquartered"
    assert observation.evidence == f'Page 1 of "Board minutes": "{HQ_QUOTE}"'
    [row] = _provenance_rows(db_session, project.id)
    assert row.property_name == "status"
    assert row.quote == HQ_QUOTE
    assert many.status_code == 422, many.text
    assert "One quote backs one value" in many.json()["detail"]


def test_branch_writes_land_on_the_branch_copy_and_leave_main_untouched(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity_id = _seed(db_session, project).id
    paged = make_paged_document(db_session, project)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"evidence-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(UTC),
    )
    db_session.add(branch)
    db_session.commit()
    on_branch = {"X-Lodge-Branch-Id": str(branch.id)}

    response = _assert(admin_client, entity_id, "headquarters", _body(paged), headers=on_branch)

    assert response.status_code == 201, response.text
    db_session.expire_all()
    with selected_branch_scope(branch.id):
        working = visible_scoped_row_or_none(db_session, Entity, entity_id)
    assert working is not None
    working_id = working.id
    assert working_id != entity_id
    assert response.json()["entity_id"] == str(working_id)
    [row] = _provenance_rows(db_session, project.id)
    assert row.project_branch_id == branch.id
    assert row.entity_id == working_id
    [edge] = _quote_edges(db_session, paged.id)
    assert edge.project_branch_id == branch.id
    assert edge.downstream_id == working_id

    main = admin_client.get(f"/api/ontology/entities/{entity_id}").json()
    assert "headquarters" not in (main.get("properties") or {})
    main_provenance = admin_client.get(
        f"/api/ontology/entities/{entity_id}/properties/headquarters/provenance"
    ).json()
    assert main_provenance["records"] == []
    branch_provenance = admin_client.get(
        f"/api/ontology/entities/{entity_id}/properties/headquarters/provenance",
        headers=on_branch,
    ).json()
    assert [r["citation"]["quote"] for r in branch_provenance["records"]] == [HQ_QUOTE]


def _tenant_with_owner(session: Session, slug: str) -> tuple[User, Project]:
    tenant = Tenant(id=uuid.uuid4(), name=slug, slug=f"{slug}-{uuid.uuid4().hex[:6]}")
    session.add(tenant)
    session.commit()
    owner = User(
        id=uuid.uuid4(),
        email=f"owner-{uuid.uuid4().hex[:6]}@{slug}.test",
        display_name=f"{slug} owner",
        hashed_password=hash_password("testpass"),
        is_active=True,
        auth_provider="local",
        tenant_id=tenant.id,
    )
    session.add(owner)
    session.commit()
    project = Project(
        id=uuid.uuid4(), name=slug, description="", owner_id=owner.id, tenant_id=tenant.id
    )
    session.add(project)
    session.commit()
    return owner, project


def test_another_tenant_cannot_write_or_cite_across_the_boundary(
    client: TestClient, db_session: Session
) -> None:
    owner_a, project_a = _tenant_with_owner(db_session, "evidence-a")
    owner_b, project_b = _tenant_with_owner(db_session, "evidence-b")
    entity_a = _seed(db_session, project_a)
    entity_b = _seed(db_session, project_b)
    paged_a = make_paged_document(db_session, project_a)
    # Taken up front so no assertion reloads an ORM instance after expire_all.
    project_a_id, project_b_id = project_a.id, project_b.id
    entity_a_id, entity_b_id = entity_a.id, entity_b.id
    as_a, as_b = _bearer(owner_a), _bearer(owner_b)

    intruder = _assert(client, entity_a_id, "headquarters", _body(paged_a), headers=as_b)
    foreign_document = _assert(client, entity_b_id, "headquarters", _body(paged_a), headers=as_b)
    owner = _assert(client, entity_a_id, "headquarters", _body(paged_a), headers=as_a)

    assert intruder.status_code == 404, intruder.text
    assert foreign_document.status_code == 404, foreign_document.text
    assert foreign_document.json()["detail"] == "Document not found"
    assert owner.status_code == 201, owner.text
    assert _provenance_rows(db_session, project_b_id) == []
    assert [row.entity_id for row in _provenance_rows(db_session, project_a_id)] == [entity_a_id]
    provenance = client.get(
        f"/api/ontology/entities/{entity_a_id}/properties/headquarters/provenance",
        headers=as_b,
    )
    assert provenance.status_code == 404


def test_a_quote_is_withheld_once_its_document_cannot_be_read(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity = _seed(db_session, project)
    paged = make_paged_document(db_session, project)
    assert _assert(admin_client, entity.id, "headquarters", _body(paged)).status_code == 201
    paged.document.deleted_at = datetime.now(UTC)
    db_session.add(paged.document)
    db_session.commit()

    provenance = admin_client.get(
        f"/api/ontology/entities/{entity.id}/properties/headquarters/provenance"
    ).json()
    citations = admin_client.get(f"/api/assets/entity/{entity.id}/citations").json()

    [evidence] = provenance["records"]
    assert evidence["citation"]["quote"] is None
    assert evidence["citation"]["quote_withheld"] is True
    assert evidence["citation"]["document_title"] is None
    assert evidence["citation"]["page_number"] == 1
    quoted = [c for c in citations["citations"] if c["edge_type"] == "quotes_from"]
    assert all(c["quote"] is None and c["quote_withheld"] for c in quoted)


def test_an_api_key_needs_the_document_read_scope_to_cite_a_page(
    client: TestClient, db_session: Session
) -> None:
    owner, project = _tenant_with_owner(db_session, "evidence-key")
    entity = _seed(db_session, project)
    paged = make_paged_document(db_session, project)

    def key(scopes: list[str]) -> dict[str, str]:
        issued = issue_api_key(
            db_session,
            name=f"agent-{uuid.uuid4().hex[:8]}",
            created_by=owner.id,
            user_id=owner.id,
            tenant_id=owner.tenant_id,
            project_ids=[project.id],
            scopes=scopes,
        )
        db_session.commit()
        return {"Authorization": f"Bearer {issued.plaintext}"}

    write_only = _assert(
        client, entity.id, "headquarters", _body(paged), headers=key(["write:entities"])
    )
    both = _assert(
        client,
        entity.id,
        "headquarters",
        _body(paged),
        headers=key(["write:entities", "read:documents"]),
    )

    assert write_only.status_code == 403, write_only.text
    assert both.status_code == 201, both.text
    assert [row.entity_id for row in _provenance_rows(db_session, project.id)] == [entity.id]


def test_a_corrected_citation_drops_the_quote_verified_at_the_old_passage(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entity = _seed(db_session, project)
    paged = make_paged_document(db_session, project)
    assert _assert(admin_client, entity.id, "headquarters", _body(paged)).status_code == 201
    edge = db_session.exec(
        select(AssetEdge).where(
            col(AssetEdge.downstream_id) == entity.id,
            col(AssetEdge.edge_type) == "quotes_from",
        )
    ).one()
    assert edge.edge_metadata["quote"] == HQ_QUOTE

    corrected = admin_client.patch(
        f"/api/citations/{edge.id}", json={"cited_locator": {"page_number": 2}}
    )

    assert corrected.status_code == 200, corrected.text
    db_session.expire_all()
    assert "quote" not in (db_session.get(AssetEdge, edge.id).edge_metadata or {})
    citations = admin_client.get(f"/api/assets/entity/{entity.id}/citations").json()
    [citation] = [c for c in citations["citations"] if c["edge_type"] == "quotes_from"]
    assert citation["quote"] is None
    [row] = _provenance_rows(db_session, project.id)
    assert row.quote == HQ_QUOTE
