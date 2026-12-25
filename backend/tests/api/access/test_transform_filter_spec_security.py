"""Compiler rejection tests for transform filter specs."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.transforms.filter_spec import InvalidFilterSpecError, compile_filter_spec
from backend.tests.api.pipelines.transform_filter_spec_test_helpers import seed_datatable

pytestmark = pytest.mark.integration


class TestCompilerSecurityRejections:
    """Each test pins a specific injection / abuse vector."""

    def test_unknown_operator_rejected(self, db_session: Session, project: Project) -> None:
        dt = seed_datatable(db_session, project)
        with pytest.raises(InvalidFilterSpecError):
            compile_filter_spec(
                db_session,
                project_id=project.id,
                spec={
                    "source_datatable_id": str(dt.id),
                    "filters": [
                        {
                            "column": "age",
                            "operator": "; DROP TABLE foo; --",
                            "value": 1,
                        }
                    ],
                },
            )

    def test_bad_column_name_rejected(self, db_session: Session, project: Project) -> None:
        dt = seed_datatable(db_session, project)
        with pytest.raises(InvalidFilterSpecError):
            compile_filter_spec(
                db_session,
                project_id=project.id,
                spec={
                    "source_datatable_id": str(dt.id),
                    "filters": [
                        {
                            "column": "id; DROP TABLE foo",
                            "operator": "eq",
                            "value": 1,
                        }
                    ],
                },
            )

    def test_unknown_column_rejected(self, db_session: Session, project: Project) -> None:
        """A well-formed identifier that isn't actually a column
        of the source must be rejected at compile time."""
        dt = seed_datatable(db_session, project)
        with pytest.raises(InvalidFilterSpecError):
            compile_filter_spec(
                db_session,
                project_id=project.id,
                spec={
                    "source_datatable_id": str(dt.id),
                    "filters": [
                        {"column": "ssn", "operator": "eq", "value": "x"},
                    ],
                },
            )

    def test_cross_project_source_rejected(
        self,
        db_session: Session,
        project: Project,
        admin_user,
    ) -> None:
        """source_datatable_id must reference a table in the
        caller's ``project_id`` arg - same posture used
        for cross-project input rejection. Reuse admin_user
        as the owner of both projects since the rejection is
        about the project_id arg, not ownership."""
        other_proj = Project(
            id=uuid.uuid4(),
            name="other-proj",
            description="not yours",
            owner_id=admin_user.id,
        )
        db_session.add(other_proj)
        db_session.commit()
        other_dt = seed_datatable(db_session, other_proj, name="secret")

        with pytest.raises(InvalidFilterSpecError):
            compile_filter_spec(
                db_session,
                project_id=project.id,  # different from other_dt's project
                spec={
                    "source_datatable_id": str(other_dt.id),
                    "filters": [],
                },
            )

    def test_bad_aggregation_function_rejected(self, db_session: Session, project: Project) -> None:
        dt = seed_datatable(db_session, project)
        with pytest.raises(InvalidFilterSpecError):
            compile_filter_spec(
                db_session,
                project_id=project.id,
                spec={
                    "source_datatable_id": str(dt.id),
                    "aggregations": [
                        {
                            "function": "string_agg",  # not in allowlist
                            "column": "name",
                            "alias": "names",
                        }
                    ],
                },
            )

    def test_unsupported_value_type_rejected(self, db_session: Session, project: Project) -> None:
        """Only str/int/float/bool/None values supported. A
        nested object would otherwise reach the SQL builder."""
        dt = seed_datatable(db_session, project)
        with pytest.raises(InvalidFilterSpecError):
            compile_filter_spec(
                db_session,
                project_id=project.id,
                spec={
                    "source_datatable_id": str(dt.id),
                    "filters": [
                        {
                            "column": "age",
                            "operator": "eq",
                            "value": {"nested": "object"},
                        }
                    ],
                },
            )

    def test_nul_byte_in_string_rejected(self, db_session: Session, project: Project) -> None:
        """A NUL byte inside an E'...' literal would either
        confuse psycopg2 at execution time OR confuse the
        sqlparse tokenizer. Reject at compile time."""
        dt = seed_datatable(db_session, project)
        with pytest.raises(InvalidFilterSpecError):
            compile_filter_spec(
                db_session,
                project_id=project.id,
                spec={
                    "source_datatable_id": str(dt.id),
                    "filters": [
                        {
                            "column": "name",
                            "operator": "eq",
                            "value": "alice\x00malicious",
                        }
                    ],
                },
            )

    def test_nan_value_rejected(self, db_session: Session, project: Project) -> None:
        dt = seed_datatable(db_session, project)
        with pytest.raises(InvalidFilterSpecError):
            compile_filter_spec(
                db_session,
                project_id=project.id,
                spec={
                    "source_datatable_id": str(dt.id),
                    "filters": [
                        {"column": "age", "operator": "eq", "value": float("nan")},
                    ],
                },
            )

    def test_alias_collision_rejected(self, db_session: Session, project: Project) -> None:
        dt = seed_datatable(db_session, project)
        with pytest.raises(InvalidFilterSpecError):
            compile_filter_spec(
                db_session,
                project_id=project.id,
                spec={
                    "source_datatable_id": str(dt.id),
                    "group_by": ["name"],
                    "aggregations": [
                        {"function": "count", "column": "*", "alias": "name"},
                    ],
                },
            )

    def test_group_by_without_aggregation_rejected(
        self, db_session: Session, project: Project
    ) -> None:
        """group_by alone is a degenerate spec - operators
        accidentally write SELECT col FROM ... GROUP BY col
        which is just a DISTINCT. Reject so the operator
        explicitly opts in to an aggregation."""
        dt = seed_datatable(db_session, project)
        with pytest.raises(InvalidFilterSpecError):
            compile_filter_spec(
                db_session,
                project_id=project.id,
                spec={
                    "source_datatable_id": str(dt.id),
                    "group_by": ["name"],
                },
            )

    def test_oversized_filters_rejected(self, db_session: Session, project: Project) -> None:
        """Defense-in-depth: a malicious or typoed spec with
        thousands of OR'd conditions would let a single create
        request build an enormous SELECT."""
        dt = seed_datatable(db_session, project)
        with pytest.raises(InvalidFilterSpecError):
            compile_filter_spec(
                db_session,
                project_id=project.id,
                spec={
                    "source_datatable_id": str(dt.id),
                    "filters": [
                        {"column": "age", "operator": "eq", "value": i} for i in range(100)
                    ],
                },
            )

    def test_oversized_limit_rejected(self, db_session: Session, project: Project) -> None:
        dt = seed_datatable(db_session, project)
        with pytest.raises(InvalidFilterSpecError):
            compile_filter_spec(
                db_session,
                project_id=project.id,
                spec={
                    "source_datatable_id": str(dt.id),
                    "limit": 999_999_999,
                },
            )
