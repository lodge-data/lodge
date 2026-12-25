"""Previewing a Main function from a branch must not write to the function row."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.automation import Function
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import function_runtime
from backend.tests.integration.branches.branch_merge_helpers import new_branch

STORED = 'def run(context):\n    return {"outputs": [], "summary": {"from": "stored"}}\n'
DRAFT = 'def run(context):\n    return {"outputs": [], "summary": {"from": "draft"}}\n'


def test_a_branch_run_previews_a_main_function_without_touching_it(
    db_session: Session, project: Project, monkeypatch
) -> None:
    function = Function(
        tenant_id=project.tenant_id, project_id=project.id, name="Assess", source_code=STORED
    )
    db_session.add(function)
    db_session.commit()
    branch = new_branch(db_session, project)
    executed: dict[str, Any] = {}

    def fake_subprocess(fn, context, allowed, *, source_code=None):
        executed["source"] = source_code
        executed["row_source"] = fn.source_code
        return {"outputs": [], "summary": {}}

    monkeypatch.setattr(function_runtime, "_execute_function_subprocess", fake_subprocess)

    with project_branch_scope(branch.id):
        function_runtime.preview_function_source(
            db_session, project=project, function=function, source_code=DRAFT
        )
        function_runtime.preview_function_source(db_session, project=project, function=function)

    # The draft ran without being assigned to the stored row, which branch
    # scope refuses for a Main object, and the stored source is untouched.
    assert executed["row_source"] == STORED
    assert function.source_code == STORED
    assert executed["source"] == STORED


def test_a_draft_source_reaches_the_sandbox(
    db_session: Session, project: Project, monkeypatch
) -> None:
    function = Function(
        tenant_id=project.tenant_id, project_id=project.id, name="Assess", source_code=STORED
    )
    db_session.add(function)
    db_session.flush()
    seen: list[str | None] = []
    monkeypatch.setattr(
        function_runtime,
        "_execute_function_subprocess",
        lambda fn, context, allowed, *, source_code=None: (
            seen.append(source_code) or {"outputs": [], "summary": {}}
        ),
    )

    function_runtime.preview_function_source(
        db_session, project=project, function=function, source_code=DRAFT
    )

    assert seen == [DRAFT]
    assert function.source_code == STORED
