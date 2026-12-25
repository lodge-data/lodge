from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.scripts.ontology.ontology_e2e_scale_harness import (
    _parse_args,
    _project_id_for_run,
)


class RecordingSession:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, value: object) -> None:
        self.added.append(value)

    def flush(self) -> None:
        return None


def test_e2e_scale_harness_accepts_create_project_instead_of_project_id() -> None:
    args = _parse_args(
        [
            "--create-project",
            "--max-fixture-sql-stage-seconds",
            "insert_relationships=60",
        ]
    )

    assert args.create_project is True
    assert args.project_id is None
    assert args.max_fixture_sql_stage_seconds == ["insert_relationships=60"]


def test_e2e_scale_harness_create_project_inserts_owner_and_project() -> None:
    args = _parse_args(["--create-project"])
    session = RecordingSession()

    project_id, created = _project_id_for_run(
        session,  # type: ignore[arg-type]
        args=args,
        batch_tag="unit-create-project",
    )

    assert len(session.added) == 2
    owner = session.added[0]
    project = session.added[1]
    assert isinstance(owner, User)
    assert isinstance(project, Project)
    assert project_id == project.id
    assert project.owner_id == owner.id
    assert created == {
        "project_id": str(project.id),
        "owner_id": str(project.owner_id),
        "project_name": "Ontology scale harness unit-create-project",
    }


def test_e2e_scale_harness_create_project_clamps_project_name() -> None:
    args = _parse_args(["--create-project"])
    session = RecordingSession()

    _, created = _project_id_for_run(
        session,  # type: ignore[arg-type]
        args=args,
        batch_tag="x" * 1_000,
    )

    assert created is not None
    assert len(created["project_name"]) == 512


def test_e2e_scale_harness_created_project_name_is_capped() -> None:
    args = _parse_args(["--create-project"])
    session = RecordingSession()

    _, created = _project_id_for_run(
        session,  # type: ignore[arg-type]
        args=args,
        batch_tag="x" * 600,
    )

    project = session.added[1]
    assert isinstance(project, Project)
    assert len(project.name) == 512
    assert created is not None
    assert created["project_name"] == project.name
