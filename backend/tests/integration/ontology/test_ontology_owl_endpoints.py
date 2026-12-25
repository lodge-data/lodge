"""Endpoint and project-scope integration tests for ontology OWL import/export."""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from rdflib import OWL, RDF, RDFS, Graph, Literal, URIRef
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology import CONFLICT_ERROR, CONFLICT_SKIP, tenant_namespace
from backend.tests.integration.ontology.ontology_owl_helpers import (
    bind_session,
    build_graph,
    create_type_definition,
    list_type_definitions,
    make_app,
    other_project,
    parse_graph,
    seed_basic_library,
)

pytestmark = pytest.mark.integration


class TestExportEndpoint:
    def test_export_default_turtle(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        seed_basic_library(db_session, tenant_id=None, project_id=project.id)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.get(
            "/api/admin/ontology/owl/export",
            params={"project_id": str(project.id)},
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/turtle")
        body = response.text
        assert "owl:Class" in body or "a owl:Class" in body or "Class" in body
        assert "Person" in body

    def test_export_rdfxml(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        seed_basic_library(db_session, tenant_id=None, project_id=project.id)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.get(
            "/api/admin/ontology/owl/export",
            params={"format": "rdfxml", "project_id": str(project.id)},
        )
        assert response.status_code == 200
        assert "application/rdf+xml" in response.headers["content-type"]
        assert b"<?xml" in response.content[:64]

    def test_export_json_ld(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        seed_basic_library(db_session, tenant_id=None, project_id=project.id)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.get(
            "/api/admin/ontology/owl/export",
            params={"format": "json-ld", "project_id": str(project.id)},
        )
        assert response.status_code == 200
        assert "application/ld+json" in response.headers["content-type"]
        json.loads(response.content)

    def test_export_invalid_format_422(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.get(
            "/api/admin/ontology/owl/export",
            params={"format": "yaml", "project_id": str(project.id)},
        )
        assert response.status_code == 422

    def test_export_empty_library(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.get(
            "/api/admin/ontology/owl/export",
            params={"project_id": str(project.id)},
        )
        assert response.status_code == 200
        Graph().parse(data=response.text, format="turtle")


class TestImportEndpoint:
    def _seed_and_export(
        self,
        db_session: Session,
        *,
        tenant_id: uuid.UUID | None,
        project_id: uuid.UUID,
    ) -> str:
        seed_basic_library(db_session, tenant_id=tenant_id, project_id=project_id)
        graph = build_graph(db_session, tenant_id=tenant_id, project_id=project_id)
        return graph.serialize(format="turtle")

    def test_import_round_trip_into_clean_tenant(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        donor_project = other_project(db_session, project)
        donor_tenant = donor_project.id
        turtle = self._seed_and_export(
            db_session,
            tenant_id=donor_tenant,
            project_id=donor_project.id,
        )
        donor_ns = str(tenant_namespace(donor_tenant))
        platform_ns = str(tenant_namespace(None))
        turtle = turtle.replace(donor_ns, platform_ns)

        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/ontology/owl/import",
            json={
                "format": "turtle",
                "data": turtle,
                "conflict_policy": CONFLICT_SKIP,
                "project_id": str(project.id),
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body["types_created"]) == {"person", "organization"}
        assert body["relationships_created"] == ["employed_by"], body
        assert body["warnings"] == []

    def test_import_file_round_trip_into_clean_tenant(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        donor_project = other_project(db_session, project)
        donor_tenant = donor_project.id
        turtle = self._seed_and_export(
            db_session,
            tenant_id=donor_tenant,
            project_id=donor_project.id,
        )
        donor_ns = str(tenant_namespace(donor_tenant))
        platform_ns = str(tenant_namespace(None))
        turtle = turtle.replace(donor_ns, platform_ns)

        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/ontology/owl/import-file",
            data={
                "format": "turtle",
                "conflict_policy": CONFLICT_SKIP,
                "project_id": str(project.id),
            },
            files={"file": ("ontology.ttl", turtle.encode("utf-8"), "text/turtle")},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body["types_created"]) == {"person", "organization"}
        assert body["relationships_created"] == ["employed_by"]

    def test_import_invalid_format_422(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/ontology/owl/import",
            json={"format": "yaml", "data": "x", "project_id": str(project.id)},
        )
        assert response.status_code == 422

    def test_import_unknown_conflict_policy_422(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/ontology/owl/import",
            json={
                "format": "turtle",
                "data": "",
                "conflict_policy": "merge",
                "project_id": str(project.id),
            },
        )
        assert response.status_code == 422

    def test_import_malformed_payload_422(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/ontology/owl/import",
            json={
                "format": "turtle",
                "data": "@prefix this is not valid turtle",
                "project_id": str(project.id),
            },
        )
        assert response.status_code == 422

    def test_import_rdfxml_rejected_for_xxe_safety(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/ontology/owl/import",
            json={
                "format": "rdfxml",
                "data": "<rdf:RDF/>",
                "conflict_policy": CONFLICT_SKIP,
                "project_id": str(project.id),
            },
        )
        assert response.status_code == 422
        assert "must be one of" in response.json()["detail"]

    def test_import_oversize_payload_413(
        self,
        monkeypatch: pytest.MonkeyPatch,
        db_session: Session,
        admin_user: User,
        project: Project,
    ) -> None:
        monkeypatch.setattr("backend.api.admin_ontology.owl._MAX_IMPORT_BYTES", 32)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        payload = "À" * 17
        assert len(payload) <= 32
        assert len(payload.encode("utf-8")) > 32
        response = client.post(
            "/api/admin/ontology/owl/import",
            json={"format": "turtle", "data": payload, "project_id": str(project.id)},
        )
        assert response.status_code == 413

    def test_import_file_oversize_payload_413(
        self,
        monkeypatch: pytest.MonkeyPatch,
        db_session: Session,
        admin_user: User,
        project: Project,
    ) -> None:
        monkeypatch.setattr("backend.api.admin_ontology.owl._MAX_IMPORT_BYTES", 32)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/ontology/owl/import-file",
            data={
                "format": "turtle",
                "conflict_policy": CONFLICT_SKIP,
                "project_id": str(project.id),
            },
            files={"file": ("too-large.ttl", b"a" * 33, "text/turtle")},
        )
        assert response.status_code == 413

    def test_import_parse_error_does_not_leak_paths(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/ontology/owl/import",
            json={
                "format": "turtle",
                "data": "@@@ not turtle",
                "project_id": str(project.id),
            },
        )
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert "/Users/" not in detail
        assert "site-packages" not in detail
        assert "rdflib" not in detail.lower()

    def test_import_with_error_policy_409_on_collision(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        seed_basic_library(db_session, tenant_id=None, project_id=project.id)
        graph = build_graph(db_session, tenant_id=None, project_id=project.id)
        turtle = graph.serialize(format="turtle")
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        response = client.post(
            "/api/admin/ontology/owl/import",
            json={
                "format": "turtle",
                "data": turtle,
                "conflict_policy": CONFLICT_ERROR,
                "project_id": str(project.id),
            },
        )
        assert response.status_code == 409


class TestProjectScope:
    def test_export_only_selected_project(self, db_session: Session, project: Project) -> None:
        tenant_a = project.id
        tenant_b = other_project(db_session, project).id
        seed_basic_library(db_session, tenant_id=tenant_a)
        create_type_definition(
            db_session,
            tenant_id=tenant_b,
            name="b_secret",
            display_name="B Secret",
        )
        db_session.commit()

        graph_a = build_graph(db_session, tenant_id=tenant_a)
        b_secret_iri = URIRef(f"{tenant_namespace(tenant_b)}types/b_secret")
        person_iri = URIRef(f"{tenant_namespace(tenant_a)}types/person")
        assert (person_iri, RDF.type, OWL.Class) in graph_a
        assert (b_secret_iri, RDF.type, OWL.Class) not in graph_a

    def test_import_writes_only_to_selected_project(
        self, db_session: Session, project: Project
    ) -> None:
        tenant_a = project.id
        graph = Graph()
        cls = URIRef(f"{tenant_namespace(tenant_a)}types/imported")
        graph.add((cls, RDF.type, OWL.Class))
        graph.add((cls, RDFS.label, Literal("Imported")))

        report = parse_graph(
            db_session,
            tenant_id=None,
            project_id=project.id,
            graph=graph,
        )
        db_session.commit()
        assert "imported" in report.types_created

        rows_project = {
            type_definition.name
            for type_definition in list_type_definitions(
                db_session,
                tenant_id=None,
                project_id=project.id,
            )
        }
        assert "imported" in rows_project

        rows_a = {
            type_definition.name
            for type_definition in list_type_definitions(db_session, tenant_id=tenant_a)
        }
        assert "imported" not in rows_a
