"""Integration tests for /api/transforms/{tid}/tests."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.tests.api.pipelines.transform_test_api_helpers import PYTHON_IDENTITY, seed_transform

pytestmark = pytest.mark.integration


class TestCreate:
    def test_create_201_returns_full_payload(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        res = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "passes-with-evens",
                "description": "two even rows in -> same out",
                "fixture_inputs": {"src": [{"id": 2, "label": "a"}]},
                "expected_output": [{"id": 2, "label": "a"}],
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["name"] == "passes-with-evens"
        assert body["last_outcome"] is None
        assert body["transform_id"] == str(t.id)
        assert body["fixture_inputs"] == {"src": [{"id": 2, "label": "a"}]}

    def test_duplicate_name_409(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        payload = {
            "name": "dupe",
            "fixture_inputs": {"src": []},
            "expected_output": [],
        }
        first = admin_client.post(f"/api/transforms/{t.id}/tests", json=payload)
        assert first.status_code == 201
        second = admin_client.post(f"/api/transforms/{t.id}/tests", json=payload)
        assert second.status_code == 409
        assert "already exists" in second.json()["detail"]

    def test_unknown_transform_404(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.post(
            f"/api/transforms/{uuid.uuid4()}/tests",
            json={"name": "x", "fixture_inputs": {}, "expected_output": []},
        )
        assert res.status_code == 404

    def test_blank_name_rejected_422(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        res = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "   ",
                "fixture_inputs": {},
                "expected_output": [],
            },
        )
        assert res.status_code == 422

    def test_oversized_fixture_rejected_422(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """Fixture rows over MAX_FIXTURE_ROWS rejected at write
        time so a one-megabyte paste can't peak the API
        server's memory."""
        t = seed_transform(db_session, project)
        oversized = [{"id": i} for i in range(10_001)]
        res = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "huge",
                "fixture_inputs": {"src": oversized},
                "expected_output": [],
            },
        )
        assert res.status_code == 422


class TestList:
    def test_list_returns_summaries(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        for i in range(3):
            admin_client.post(
                f"/api/transforms/{t.id}/tests",
                json={
                    "name": f"t-{i}",
                    "fixture_inputs": {"src": [{"id": i}]},
                    "expected_output": [{"id": i}],
                },
            )
        res = admin_client.get(f"/api/transforms/{t.id}/tests")
        assert res.status_code == 200
        body = res.json()
        assert len(body) == 3
        # Summary shape — no fixture / expected JSONB.
        first = body[0]
        assert "fixture_input_count" in first
        assert "expected_row_count" in first
        assert "fixture_inputs" not in first
        assert "expected_output" not in first


class TestRead:
    def test_read_200(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        created = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "read-me",
                "fixture_inputs": {"src": [{"id": 7}]},
                "expected_output": [{"id": 7}],
            },
        ).json()
        res = admin_client.get(f"/api/transforms/{t.id}/tests/{created['id']}")
        assert res.status_code == 200
        body = res.json()
        assert body["name"] == "read-me"
        assert body["fixture_inputs"] == {"src": [{"id": 7}]}

    def test_cross_transform_swap_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """A test on transform A should NOT be readable via
        transform B's URL — anti-enumeration / cross-transform
        access defense."""
        t1 = seed_transform(db_session, project)
        t2 = seed_transform(db_session, project)
        created = admin_client.post(
            f"/api/transforms/{t1.id}/tests",
            json={
                "name": "scoped-to-t1",
                "fixture_inputs": {"src": []},
                "expected_output": [],
            },
        ).json()
        res = admin_client.get(f"/api/transforms/{t2.id}/tests/{created['id']}")
        assert res.status_code == 404


class TestDelete:
    def test_delete_204(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        created = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "delete-me",
                "fixture_inputs": {"src": []},
                "expected_output": [],
            },
        ).json()
        res = admin_client.delete(f"/api/transforms/{t.id}/tests/{created['id']}")
        assert res.status_code == 204
        # Subsequent GET 404s.
        gone = admin_client.get(f"/api/transforms/{t.id}/tests/{created['id']}")
        assert gone.status_code == 404


class TestAccessControl:
    def test_non_member_cannot_create(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """A user with no project access can't author tests
        (the gate is :func:`verify_project_access`, same as
        every other transform endpoint)."""
        t = seed_transform(db_session, project)
        res = user_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "evil",
                "fixture_inputs": {},
                "expected_output": [],
            },
        )
        # 403 (verify_project_access) — anti-enumeration in some
        # configs returns 404; both are correct.
        assert res.status_code in (403, 404)

    def test_non_member_cannot_run(
        self,
        admin_client: TestClient,
        normal_user,
        db_session: Session,
        project: Project,
    ) -> None:
        # admin_client + user_client share the same underlying
        # TestClient, so requesting both fixtures would leave
        # whichever was set up LAST as the active token. Mint
        # the non-admin token directly + flip the header.
        import backend.core.auth.tokens as tokens

        t = seed_transform(db_session, project)
        created = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "guard",
                "fixture_inputs": {"src": []},
                "expected_output": [],
            },
        ).json()
        non_admin_token = tokens.issue_token_pair(normal_user).access_token
        admin_client.headers.update({"Authorization": f"Bearer {non_admin_token}"})
        res = admin_client.post(f"/api/transforms/{t.id}/tests/{created['id']}/run")
        assert res.status_code in (403, 404)


class TestUpdate:
    def test_patch_name_persists(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        created = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "old-name",
                "fixture_inputs": {"src": []},
                "expected_output": [],
            },
        ).json()
        res = admin_client.patch(
            f"/api/transforms/{t.id}/tests/{created['id']}",
            json={"name": "new-name"},
        )
        assert res.status_code == 200
        assert res.json()["name"] == "new-name"

    def test_patch_clears_last_run_snapshot(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """After a run, editing the fixture/expected MUST clear
        the last-run snapshot — leaving a stale `pass` against
        the prior expected_output would mislead operators."""
        t = seed_transform(db_session, project, source_code=PYTHON_IDENTITY)
        created = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "snap-clear",
                "fixture_inputs": {"src": [{"id": 1}]},
                "expected_output": [{"id": 1}],
            },
        ).json()
        # Run -> last_outcome = pass.
        ran = admin_client.post(f"/api/transforms/{t.id}/tests/{created['id']}/run").json()
        assert ran["last_outcome"] == "pass"
        # Edit -> snapshot fields cleared.
        patched = admin_client.patch(
            f"/api/transforms/{t.id}/tests/{created['id']}",
            json={"expected_output": [{"id": 99}]},
        ).json()
        assert patched["last_outcome"] is None
        assert patched["last_run_at"] is None
        assert patched["last_actual_output"] is None

    def test_patch_no_op_doesnt_clear_snapshot(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        """A PATCH that re-asserts the same values should not
        churn the row — pin the no-op guard so a future writer
        can't accidentally clobber outcome state on every save."""
        t = seed_transform(db_session, project, source_code=PYTHON_IDENTITY)
        created = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "noop",
                "fixture_inputs": {"src": [{"id": 1}]},
                "expected_output": [{"id": 1}],
            },
        ).json()
        admin_client.post(f"/api/transforms/{t.id}/tests/{created['id']}/run")
        patched = admin_client.patch(
            f"/api/transforms/{t.id}/tests/{created['id']}",
            json={"name": "noop"},  # same name as before
        ).json()
        assert patched["last_outcome"] == "pass"

    def test_patch_collision_409(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={"name": "a", "fixture_inputs": {}, "expected_output": []},
        )
        b = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={"name": "b", "fixture_inputs": {}, "expected_output": []},
        ).json()
        # Rename "b" to collide with "a".
        res = admin_client.patch(
            f"/api/transforms/{t.id}/tests/{b['id']}",
            json={"name": "a"},
        )
        assert res.status_code == 409
