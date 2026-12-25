"""Access, redaction, and request-boundary lineage bundle tests."""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.api.apps.lineage_bundle_export_helpers import (
    open_bundle,
    record_document_citation,
    seed_document_with_chunks,
)
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_operation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestBundleExportAccessAndLimits:
    def test_non_owner_is_404(
        self,
        user_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = seed_document_with_chunks(db_session, project, "hidden.txt", "secret")
        res = user_client.get(f"/api/assets/document/{doc.id}/lineage-bundle.zip")
        assert res.status_code == 404

    def test_entity_bundle_withholds_restricted_values_until_the_exporter_is_entitled(
        self,
        user_client: TestClient,
        normal_user: User,
        project: Project,
        db_session: Session,
    ) -> None:
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        # A bundle is an export, which admits only a member of the project's tenant.
        normal_user.tenant_id = project.tenant_id
        db_session.add(normal_user)
        db_session.commit()
        entity = Entity(
            project_id=project.id,
            entity_type="person",
            canonical_name="Export Subject",
            aliases=["Export Subject"],
            properties={"public_role": "participant", "student_id": "S-123", "team": "rowing"},
            mention_count=1,
            context_summary="",
        )
        db_session.add(entity)
        db_session.flush()
        defined = define_dimension(db_session, project, "clearance", ["records"])
        requirement = AccessRequirements(
            frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["records"]}))})
        )
        with owner_role(db_session):
            set_rule_properties(
                db_session,
                project.id,
                AssetKind.ENTITY,
                entity.id,
                uuid.uuid4(),
                {"student_id": requirement},
            )
        restrict_operation(
            db_session, defined, "entity", entity.id, "export", "records", property_name="team"
        )
        db_session.commit()
        path = f"/api/assets/entity/{entity.id}/lineage-bundle.zip"

        res = user_client.get(path)
        assert res.status_code == 200, res.text
        manifest, files = open_bundle(res.content)
        assert manifest["assets"][0]["content_path"] == f"entity/{entity.id}.json"
        payload = json.loads(files[f"entity/{entity.id}.json"].decode("utf-8"))
        assert payload["properties"] == {"public_role": "participant"}
        assert "S-123" not in res.content.decode("latin-1")

        grant_principal(
            db_session, defined, AccessPrincipal("user", str(normal_user.id)), "records"
        )
        db_session.commit()
        manifest, files = open_bundle(user_client.get(path).content)
        payload = json.loads(files[f"entity/{entity.id}.json"].decode("utf-8"))
        assert payload["properties"] == {
            "public_role": "participant",
            "student_id": "S-123",
            "team": "rowing",
        }

    def test_export_only_restriction_omits_content_but_keeps_the_read(
        self,
        user_client: TestClient,
        normal_user: User,
        admin_user: User,
        project: Project,
        db_session: Session,
    ) -> None:
        normal_user.tenant_id = project.tenant_id
        db_session.add(normal_user)
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        cited = seed_document_with_chunks(db_session, project, "cited.txt", "Exported body.")
        citer = seed_document_with_chunks(db_session, project, "citer.txt", "I cite it.")
        record_document_citation(db_session, citer=citer, cited=cited, user_id=admin_user.id)
        defined = define_dimension(db_session, project, "release", ["external"])
        restrict_operation(db_session, defined, "document", cited.id, "export", "external")
        db_session.commit()

        res = user_client.get(f"/api/assets/document/{citer.id}/lineage-bundle.zip")
        assert res.status_code == 200, res.text
        manifest, files = open_bundle(res.content)
        entries = {entry["id"]: entry for entry in manifest["assets"]}
        assert entries[str(cited.id)]["accessible"] is False
        assert entries[str(cited.id)]["content_path"] is None
        assert entries[str(citer.id)]["accessible"] is True
        assert not any(name.startswith(f"document/{cited.id}") for name in files)
        lineage = user_client.get(
            f"/api/assets/document/{cited.id}/lineage",
            params={"direction": "downstream", "depth": 1},
        )
        assert lineage.status_code == 200, lineage.text

        grant_principal(
            db_session, defined, AccessPrincipal("user", str(normal_user.id)), "external"
        )
        db_session.commit()
        manifest, files = open_bundle(
            user_client.get(f"/api/assets/document/{citer.id}/lineage-bundle.zip").content
        )
        entries = {entry["id"]: entry for entry in manifest["assets"]}
        assert entries[str(cited.id)]["accessible"] is True
        assert entries[str(cited.id)]["content_path"] == f"document/{cited.id}.txt"

    def test_invalid_depth_rejected(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = seed_document_with_chunks(db_session, project, "doc.txt", "x")
        res = admin_client.get(f"/api/assets/document/{doc.id}/lineage-bundle.zip?depth=99")
        assert res.status_code == 422

    def test_truncation_header_set_when_size_cap_hits(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user: User,
    ) -> None:
        cited = seed_document_with_chunks(db_session, project, "big.txt", "lots of content " * 200)
        citer = seed_document_with_chunks(db_session, project, "citer.txt", "I cite the big one.")
        record_document_citation(db_session, citer=citer, cited=cited, user_id=admin_user.id)

        res = admin_client.get(f"/api/assets/document/{cited.id}/lineage-bundle.zip?max_bytes=1500")

        assert res.status_code == 200
        assert res.headers["X-Bundle-Truncated"] == "1"
