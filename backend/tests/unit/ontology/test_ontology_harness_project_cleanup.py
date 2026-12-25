from __future__ import annotations

from sqlmodel import Session

import backend.scripts.ontology.ontology_harness_project_cleanup as cleanup_cli
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_scale.project_cleanup import (
    HARNESS_PROJECT_NAME_PREFIX,
    HarnessProjectCleanupOptions,
    ontology_harness_project_cleanup_report,
)


def test_harness_project_cleanup_dry_run_selects_only_harness_projects(
    db_session: Session,
    project: Project,
) -> None:
    project.name = f"{HARNESS_PROJECT_NAME_PREFIX}unit-cleanup"
    normal_project = Project(name="GLP-1 Evidence Atlas", owner_id=project.owner_id)
    db_session.add(project)
    db_session.add(normal_project)
    db_session.commit()

    payload = ontology_harness_project_cleanup_report(
        db_session,
        options=HarnessProjectCleanupOptions(apply=False, include_counts=False),
    )

    assert [row["id"] for row in payload["projects"]] == [str(project.id)]
    assert payload["deleted_project_ids"] == []
    assert db_session.get(Project, project.id) is not None
    assert db_session.get(Project, normal_project.id) is not None


def test_harness_project_cleanup_apply_deletes_harness_project_only(
    db_session: Session,
    project: Project,
) -> None:
    project.name = f"{HARNESS_PROJECT_NAME_PREFIX}unit-apply"
    normal_project = Project(name="Ontology research project", owner_id=project.owner_id)
    db_session.add(project)
    db_session.add(normal_project)
    db_session.commit()
    project_id = project.id
    normal_project_id = normal_project.id

    payload = ontology_harness_project_cleanup_report(
        db_session,
        options=HarnessProjectCleanupOptions(apply=True, include_counts=False),
    )

    assert payload["deleted_project_ids"] == [str(project_id)]
    assert db_session.get(Project, project_id) is None
    assert db_session.get(Project, normal_project_id) is not None


def test_harness_project_cleanup_rejects_broad_name_prefix(
    db_session: Session,
) -> None:
    try:
        ontology_harness_project_cleanup_report(
            db_session,
            options=HarnessProjectCleanupOptions(
                apply=False,
                name_prefix="Ontology",
                include_counts=False,
            ),
        )
    except ValueError as exc:
        assert "name_prefix must start" in str(exc)
    else:
        raise AssertionError("broad cleanup prefix should fail closed")


def test_harness_cleanup_cli_apply_all_requires_explicit_all() -> None:
    try:
        cleanup_cli._parse_args(["--apply"])
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("--apply without --project-id or --all should fail")

    args = cleanup_cli._parse_args(["--apply", "--all"])
    assert args.apply is True
    assert args.all is True
