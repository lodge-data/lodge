"""Core write paths must fork a Main row inside a branch, not die at the guard.

Copy-on-write shipped opt-in, so the paths every project funnels through --
committing rows to a table, recording a per-document ingest failure, finalizing
a transform run -- still mutated the inherited Main row and raised
``BranchScopeViolation`` at flush. The operator saw work that had already
completed (the parquet written, the document parsed, the transform materialized)
thrown away at the last statement.

Each test pins the four properties that make a fork correct: the write
succeeds inside the branch, it lands on a branch-owned copy, Main is untouched,
and doing it twice reuses the first copy instead of forking again.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pandas as pd
import pytest
from sqlmodel import Session, select

from backend.core.ingestion.document_persistence import mark_staged_document_failed
from backend.core.ontology.branch_scope import (
    selected_branch_scope,
    visible_scoped_row_or_none,
)
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.transactions import commit_snapshot
from backend.core.transforms.lineage import finalize_transform_run
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE, DataTable
from backend.models.transforms import Transform
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.tests.support.isolated_reader_fixtures import (
    db_session as db_session,
)
from backend.tests.support.isolated_reader_fixtures import (
    engine as engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    owner_engine as owner_engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


@pytest.fixture(autouse=True)
def _native_branch_tables(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    storage = LocalFilesystemBackend(tmp_path / "table-storage")
    monkeypatch.setattr("backend.core.tables.storage.parquet._get_backend", lambda: storage)
    monkeypatch.setattr(
        "backend.core.tables.ingestion.core.resolve_new_table_storage_format",
        lambda: STORAGE_FORMAT_NATIVE,
    )


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def _working_copy(session: Session, branch: ProjectBranch, model: type, logical_id: uuid.UUID):
    """The row the branch sees for a Main id, read from inside the branch."""

    with selected_branch_scope(branch.id):
        return visible_scoped_row_or_none(session, model, logical_id)


def _change_count(
    session: Session,
    branch: ProjectBranch,
    resource_kind: str,
    logical_id: uuid.UUID,
) -> int:
    return len(
        session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.branch_id == branch.id)
            .where(ProjectBranchChange.resource_kind == resource_kind)
            .where(ProjectBranchChange.logical_resource_id == logical_id)
            .execution_options(include_all_project_branches=True)
        ).all()
    )


# ---------------------------------------------------------------------------
# DataTable transaction commits -- every table write funnels through here
# ---------------------------------------------------------------------------


def _main_table(session: Session, project: Project, *, name: str) -> DataTable:
    table = create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name=name,
        df=pd.DataFrame({"x": [1, 2]}),
        source_filename=f"{name}.csv",
    )
    session.commit()
    session.refresh(table)
    return table


def _commit_rows(session: Session, table_id: uuid.UUID, values: list[int], key: str):
    df = pd.DataFrame({"x": values})
    return commit_snapshot(
        session,
        datatable_id=table_id,
        df=df,
        schema_snapshot=[{"name": "x", "type": "BIGINT"}],
        idempotency_key=key,
    )


def test_committing_to_a_main_table_inside_a_branch_forks_it(
    db_session: Session,
    project: Project,
) -> None:
    table = _main_table(db_session, project, name="Ledger")
    main_live = table.live_transaction_id
    branch = _branch(db_session, project)

    with selected_branch_scope(branch.id):
        _commit_rows(db_session, table.id, [7, 8, 9], key="branch-commit-1")
        db_session.commit()

    db_session.expire_all()
    main = db_session.get(DataTable, table.id)
    assert main is not None
    assert main.project_branch_id is None
    assert main.row_count == 2
    assert main.live_transaction_id == main_live

    working = _working_copy(db_session, branch, DataTable, table.id)
    assert working is not None
    assert working.id != table.id
    assert working.project_branch_id == branch.id
    assert working.row_count == 3
    assert working.live_transaction_id != main_live
    # Physical relation names are globally unique; the copy must not reuse
    # Main's or the insert would collide.
    assert working.pg_table_name != main.pg_table_name


def test_committing_to_a_main_table_twice_reuses_one_working_copy(
    db_session: Session,
    project: Project,
) -> None:
    table = _main_table(db_session, project, name="Ledger two")
    table_id = table.id
    branch = _branch(db_session, project)

    with selected_branch_scope(branch.id):
        _commit_rows(db_session, table_id, [7, 8, 9], key="branch-commit-1")
        db_session.commit()
        # The operator's next write still names the Main id they started from.
        _commit_rows(db_session, table_id, [1, 2, 3, 4], key="branch-commit-2")
        db_session.commit()

    db_session.expire_all()
    assert _change_count(db_session, branch, "datatable", table_id) == 1
    working = _working_copy(db_session, branch, DataTable, table_id)
    assert working is not None
    assert working.row_count == 4
    assert db_session.get(DataTable, table_id).row_count == 2


def test_committing_to_a_table_on_main_still_writes_main(
    db_session: Session,
    project: Project,
) -> None:
    table = _main_table(db_session, project, name="Ledger main")

    _commit_rows(db_session, table.id, [4, 5, 6, 7], key="main-commit-1")
    db_session.commit()

    db_session.expire_all()
    main = db_session.get(DataTable, table.id)
    assert main.project_branch_id is None
    assert main.row_count == 4
    assert (
        db_session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.logical_resource_id == table.id)
            .execution_options(include_all_project_branches=True)
        ).first()
        is None
    )


def test_connector_resync_inside_a_branch_forks_without_recursive_lookup(
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    source_path = "rowing/roster-archive-urls"
    main = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Roster archive URLs",
        df=pd.DataFrame({"url": ["https://example.test/2024"]}),
        source_filename="rosters.csv",
        connector_config_id=connector.id,
        source_path=source_path,
    )
    main_id = main.id
    branch = _branch(db_session, project)

    with selected_branch_scope(branch.id):
        create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name=main.display_name,
            df=pd.DataFrame(
                {
                    "url": [
                        "https://example.test/2023",
                        "https://example.test/2024",
                    ]
                }
            ),
            source_filename="rosters.csv",
            connector_config_id=connector.id,
            source_path=source_path,
        )

    db_session.expire_all()
    unchanged_main = db_session.get(DataTable, main_id)
    assert unchanged_main is not None
    assert unchanged_main.project_branch_id is None
    assert unchanged_main.row_count == 1

    working = _working_copy(db_session, branch, DataTable, main_id)
    assert working is not None
    assert working.id != main_id
    assert working.project_branch_id == branch.id
    assert working.row_count == 2
    assert working.pg_table_name != unchanged_main.pg_table_name
    assert _change_count(db_session, branch, "datatable", main_id) == 1


# ---------------------------------------------------------------------------
# Per-document ingest failure -- the error path itself
# ---------------------------------------------------------------------------


def _main_document(session: Session, project: Project) -> Document:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_path="inbox/report.pdf",
        title="Report",
        mime_type="application/pdf",
        content_hash=uuid.uuid4().hex,
        chunk_count=3,
        processing_status="completed",
    )
    session.add(document)
    session.commit()
    session.refresh(document)
    return document


def test_failing_a_main_document_inside_a_branch_forks_it(
    db_session: Session,
    project: Project,
) -> None:
    document = _main_document(db_session, project)
    branch = _branch(db_session, project)

    with selected_branch_scope(branch.id):
        mark_staged_document_failed(
            session=db_session,
            document_id=document.id,
            processing_error="pdf partition crashed",
        )
        db_session.commit()

    db_session.expire_all()
    main = db_session.get(Document, document.id)
    assert main.processing_status == "completed"
    assert main.processing_error is None
    assert main.chunk_count == 3

    working = _working_copy(db_session, branch, Document, document.id)
    assert working is not None
    assert working.id != document.id
    assert working.project_branch_id == branch.id
    assert working.processing_status == "failed"
    assert working.processing_error == "pdf partition crashed"
    assert working.chunk_count == 0


def test_failing_a_main_document_twice_reuses_one_working_copy(
    db_session: Session,
    project: Project,
) -> None:
    document = _main_document(db_session, project)
    document_id = document.id
    branch = _branch(db_session, project)

    with selected_branch_scope(branch.id):
        mark_staged_document_failed(
            session=db_session,
            document_id=document_id,
            processing_error="first failure",
        )
        db_session.commit()
        mark_staged_document_failed(
            session=db_session,
            document_id=document_id,
            processing_error="second failure",
        )
        db_session.commit()

    db_session.expire_all()
    assert _change_count(db_session, branch, "document", document_id) == 1
    working = _working_copy(db_session, branch, Document, document_id)
    assert working is not None
    assert working.processing_error == "second failure"


def test_failing_a_document_on_main_still_writes_main(
    db_session: Session,
    project: Project,
) -> None:
    document = _main_document(db_session, project)

    mark_staged_document_failed(
        session=db_session,
        document_id=document.id,
        processing_error="parse failed",
    )
    db_session.commit()

    db_session.expire_all()
    main = db_session.get(Document, document.id)
    assert main.processing_status == "failed"
    assert main.processing_error == "parse failed"
    assert main.project_branch_id is None


# ---------------------------------------------------------------------------
# Transform run finalization -- last_run_at plus the output-asset stamp
# ---------------------------------------------------------------------------


def _main_transform(session: Session, project: Project) -> Transform:
    transform = Transform(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Nightly rollup",
        kind="sql",
        source_code="SELECT 1",
    )
    session.add(transform)
    session.commit()
    session.refresh(transform)
    return transform


def test_finalizing_a_main_transform_run_inside_a_branch_forks_it(
    db_session: Session,
    project: Project,
) -> None:
    transform = _main_transform(db_session, project)
    transform_id = transform.id
    branch = _branch(db_session, project)
    output_id = _main_table(db_session, project, name="Rollup output").id

    with selected_branch_scope(branch.id):
        finalize_transform_run(
            db_session,
            transform,
            output_asset_kind="datatable",
            output_asset_id=output_id,
            row_count=12,
        )
        db_session.commit()

    db_session.expire_all()
    main = db_session.get(Transform, transform_id)
    assert main.last_run_at is None
    assert main.output_asset_id is None
    assert main.output_asset_kind is None

    working = _working_copy(db_session, branch, Transform, transform_id)
    assert working is not None
    assert working.id != transform_id
    assert working.project_branch_id == branch.id
    assert working.last_run_at is not None
    assert working.output_asset_id == output_id
    assert working.output_asset_kind == "datatable"


def test_finalizing_a_main_transform_twice_reuses_one_working_copy(
    db_session: Session,
    project: Project,
) -> None:
    transform = _main_transform(db_session, project)
    transform_id = transform.id
    branch = _branch(db_session, project)
    first_output_id = _main_table(db_session, project, name="Rollup first").id
    second_output_id = _main_table(db_session, project, name="Rollup second").id

    with selected_branch_scope(branch.id):
        finalize_transform_run(
            db_session,
            transform,
            output_asset_kind="datatable",
            output_asset_id=first_output_id,
            row_count=1,
        )
        db_session.commit()
        # The second run starts from the row the branch now sees, exactly as
        # the executor does after a checkout.
        transform = visible_scoped_row_or_none(db_session, Transform, transform_id)
        finalize_transform_run(
            db_session,
            transform,
            output_asset_kind="datatable",
            output_asset_id=second_output_id,
            row_count=2,
        )
        db_session.commit()

    db_session.expire_all()
    assert _change_count(db_session, branch, "transform", transform_id) == 1
    working = _working_copy(db_session, branch, Transform, transform_id)
    assert working is not None
    assert working.output_asset_id == second_output_id


def test_finalizing_a_transform_run_on_main_still_writes_main(
    db_session: Session,
    project: Project,
) -> None:
    transform = _main_transform(db_session, project)
    transform_id = transform.id
    output_id = _main_table(db_session, project, name="Rollup on main").id

    finalize_transform_run(
        db_session,
        transform,
        output_asset_kind="datatable",
        output_asset_id=output_id,
        row_count=5,
    )
    db_session.commit()

    db_session.expire_all()
    main = db_session.get(Transform, transform_id)
    assert main.project_branch_id is None
    assert main.last_run_at is not None
    assert main.output_asset_id == output_id
