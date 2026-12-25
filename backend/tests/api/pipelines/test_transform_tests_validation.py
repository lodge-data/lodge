"""Integration tests for transform test validation and model shape."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.transforms.tests import TransformTest
from backend.tests.api.pipelines.transform_test_api_helpers import seed_transform

pytestmark = pytest.mark.integration


class TestFixtureValidation:
    @pytest.mark.parametrize(
        "bad_name",
        [
            "../source",
            "..\\source",
            "/etc/passwd",
            "with space",
            "name.with.dots",
            "Capital",
            "1startsdigit",
        ],
    )
    def test_path_traversal_slot_name_rejected_422(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        bad_name: str,
    ) -> None:
        t = seed_transform(db_session, project)
        res = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "evil",
                "fixture_inputs": {bad_name: [{"id": 1}]},
                "expected_output": [],
            },
        )
        assert res.status_code == 422, res.text

    def test_oversized_slot_count_rejected_422(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        too_many = {f"slot_{i}": [] for i in range(60)}
        res = admin_client.post(
            f"/api/transforms/{t.id}/tests",
            json={
                "name": "many-slots",
                "fixture_inputs": too_many,
                "expected_output": [],
            },
        )
        assert res.status_code == 422


class TestModelShape:
    def test_test_belongs_to_transform_via_fk(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        t = seed_transform(db_session, project)
        test = TransformTest(
            id=uuid.uuid4(),
            transform_id=t.id,
            name="db-roundtrip",
            fixture_inputs={"src": []},
            expected_output=[],
        )
        db_session.add(test)
        db_session.commit()
        db_session.refresh(test)
        assert test.transform_id == t.id
        assert test.last_outcome is None
