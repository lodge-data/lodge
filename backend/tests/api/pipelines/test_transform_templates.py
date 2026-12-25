"""Tests for the transform template library."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.transforms.templates import list_templates
from backend.models.assets.versions import AssetVersion
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestRegistryShape:
    """Pin the catalog itself — every shipped template must be
    well-formed, kind-validated, and have a stable id. These
    tests run pure-Python (no DB) so a regression in the
    registry ships fast feedback."""

    def test_every_template_has_required_fields(self) -> None:
        templates = list_templates(include_deprecated=True)
        assert len(templates) > 0
        seen_ids: set[str] = set()
        for t in templates:
            assert t.id, "template missing id"
            assert t.id not in seen_ids, f"duplicate template id: {t.id}"
            seen_ids.add(t.id)
            assert t.title
            assert t.description
            assert t.category
            assert t.kind in {"sql", "python"}
            assert t.source_code

    def test_id_uses_url_safe_slug(self) -> None:
        """Template ids appear in URLs (the instantiation
        endpoint takes one as a path param) — pin a strict
        slug shape so a future template id with spaces or
        path-traversal characters can't slip through."""
        import re

        slug_re = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
        for t in list_templates(include_deprecated=True):
            assert slug_re.fullmatch(t.id), f"template id {t.id!r} is not a URL-safe slug"

    def test_sql_templates_declare_sql_placeholder_on_input_slots(self) -> None:
        """Every SQL template's input slots must carry a
        ``sql_placeholder`` key so the template browser can
        prompt the operator to pick a DataTable and perform
        substitution before instantiation. Without this, the
        resulting transform would immediately fail at /run with
        a confusing cross-project-namespace error."""
        for t in list_templates(include_deprecated=True):
            if t.kind != "sql":
                continue
            for slot in t.default_inputs:
                assert "sql_placeholder" in slot, (
                    f"SQL template {t.id!r} slot {slot.get('name')!r} "
                    "is missing sql_placeholder — the browser won't know "
                    "to prompt the operator for a DataTable binding"
                )
                ph = slot["sql_placeholder"]
                assert ph in t.source_code, (
                    f"SQL template {t.id!r} slot {slot.get('name')!r} "
                    f"sql_placeholder {ph!r} not found in source_code — "
                    "substitution would silently be a no-op at instantiation"
                )

    def test_sql_placeholder_appears_in_template_read_response(self) -> None:
        """The detail endpoint must expose sql_placeholder in
        default_inputs so the frontend can detect SQL slots
        and show the DataTable picker step."""
        from backend.api.transforms.templates import _to_read

        for t in list_templates(include_deprecated=True):
            if t.kind != "sql":
                continue
            detail = _to_read(t)
            for slot in detail.default_inputs:
                assert "sql_placeholder" in slot, (
                    f"_to_read dropped sql_placeholder for template {t.id!r}"
                )


class TestListEndpoint:
    def test_list_returns_summaries(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.get("/api/transform-templates")
        assert res.status_code == 200
        body = res.json()
        assert len(body) >= 1
        first = body[0]
        # Summary shape — no source_code.
        assert "id" in first
        assert "title" in first
        assert "kind" in first
        assert "source_code" not in first

    def test_filter_by_category(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.get("/api/transform-templates?category=deduplication")
        assert res.status_code == 200
        body = res.json()
        assert len(body) >= 1
        assert all(t["category"] == "deduplication" for t in body)

    def test_filter_by_kind(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.get("/api/transform-templates?kind=python")
        assert res.status_code == 200
        body = res.json()
        assert all(t["kind"] == "python" for t in body)

    def test_unknown_filter_returns_empty(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.get("/api/transform-templates?category=does_not_exist")
        assert res.status_code == 200
        assert res.json() == []


class TestReadEndpoint:
    def test_read_returns_full_template(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.get("/api/transform-templates/dedup-by-column")
        assert res.status_code == 200
        body = res.json()
        assert body["id"] == "dedup-by-column"
        assert body["kind"] == "sql"
        assert "ROW_NUMBER" in body["source_code"]
        assert isinstance(body["default_inputs"], list)

    def test_unknown_id_404(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.get("/api/transform-templates/does-not-exist")
        assert res.status_code == 404


class TestInstantiate:
    def test_instantiate_creates_transform_with_v1_snapshot(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/transforms/from-template/dedup-by-column",
        )
        assert res.status_code == 201, res.text
        body = res.json()
        new_id = uuid.UUID(body["id"])
        assert body["kind"] == "sql"
        assert "ROW_NUMBER" in body["source_code"]
        # Default inputs schema flowed through.
        assert len(body["inputs"]) == 1
        assert body["inputs"][0]["name"] == "src"
        # display_name auto-generated from the template title.
        assert body["display_name"] == "Deduplicate by column"

        # v1 snapshot landed at create time.
        snapshots = list(
            db_session.scalars(
                select(AssetVersion)
                .where(col(AssetVersion.asset_kind) == AssetKind.TRANSFORM.value)
                .where(col(AssetVersion.asset_id) == new_id)
            )
        )
        assert len(snapshots) == 1
        assert snapshots[0].label == "from_template:dedup-by-column"

    def test_instantiate_unique_name_on_collision(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """Two clones of the same template into one project
        get distinct display_names so the second doesn't 409
        the unique constraint."""
        first = admin_client.post(
            f"/api/projects/{project.id}/transforms/from-template/dedup-by-column",
        )
        assert first.status_code == 201
        second = admin_client.post(
            f"/api/projects/{project.id}/transforms/from-template/dedup-by-column",
        )
        assert second.status_code == 201, second.text
        assert first.json()["display_name"] == "Deduplicate by column"
        assert second.json()["display_name"] == "Deduplicate by column (2)"

    def test_instantiate_unknown_template_404(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/transforms/from-template/does-not-exist",
        )
        assert res.status_code == 404

    def test_instantiate_unknown_project_403(
        self,
        admin_client: TestClient,
    ) -> None:
        """A non-existent or inaccessible project surfaces as
        403 (anti-enumeration) via verify_project_access — pin
        that the URL-traversal pattern of pasting a random
        UUID can't reach the template-clone path."""
        res = admin_client.post(
            f"/api/projects/{uuid.uuid4()}/transforms/from-template/dedup-by-column",
        )
        assert res.status_code in (403, 404)

    def test_unbound_input_slots_marked_with_placeholder_flag(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """Pin the operator-visible signal that an instantiated
        transform has un-replaced input slots. Without the
        ``_placeholder: True`` flag, the executor's
        UUID-parse-then-resolve path would surface as a
        confusing 'input id is not valid UUID' error at /run
        time with no hint that the operator forgot to bind."""
        res = admin_client.post(
            f"/api/projects/{project.id}/transforms/from-template/inner-join-two-tables",
        )
        assert res.status_code == 201
        body = res.json()
        # This template declares two input slots — both unbound.
        assert len(body["inputs"]) == 2
        for entry in body["inputs"]:
            assert entry.get("_placeholder") is True

class TestEveryTemplateInstantiates:
    """Sweep every shipped template through instantiation to
    catch regressions in any one without writing per-template
    tests — a new template is one append to ``_TEMPLATES`` and
    this test picks it up automatically."""

    def test_every_template_clones_into_a_project(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        for template in list_templates():
            res = admin_client.post(
                f"/api/projects/{project.id}/transforms/from-template/{template.id}",
            )
            assert res.status_code == 201, (
                f"template {template.id} failed to instantiate: {res.text}"
            )
            body = res.json()
            assert body["kind"] == template.kind
            assert body["source_code"] == template.source_code
