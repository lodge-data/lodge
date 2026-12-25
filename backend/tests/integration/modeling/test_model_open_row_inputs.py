"""Models stay readable after their inputs change when no row was ever restricted."""

import json
import uuid

import pandas as pd
import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.ingestion.branching import require_branch_owned_table
from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ACCESS_SOURCES_COLUMN,
    INTERNAL_ACCESS_TUPLE_COLUMN,
)
from backend.core.tables.ingestion.core import build_schema_snapshot
from backend.core.tables.transactions import commit_append, commit_snapshot
from backend.models.modeling.lifecycle import ModelRun, ModelVersion
from backend.models.project_branches import ProjectBranch
from backend.models.tables.data_tables import DataTable
from backend.modules.assets.types import AssetKind
from backend.modules.modeling.snapshot_access import capture_version, require_run, require_version
from backend.modules.permissions.data_access.contributions import set_source_contributions
from backend.modules.permissions.data_access.table_row_access import apply_table_row_rule
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_model_snapshot_access import model_case
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.tabular.test_governed_table_reader import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_governed_table_reader import world as world
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    _progress,
    complete_rule,
    save_rule,
    system,
)

pytestmark = pytest.mark.integration
TUPLE = INTERNAL_ACCESS_TUPLE_COLUMN


def _labels(*rows: tuple[str, int]) -> pd.DataFrame:
    return pd.DataFrame({"key": [key for key, _ in rows], "label": [value for _, value in rows]})


TRAINED = _labels(("a", 1), ("b", 2), ("c", 3))
#: One label edited, one removed and one added: what a round of review does.
REVIEWED = _labels(("a", 1), ("b", 20), ("d", 4))


def _write(w, frame: pd.DataFrame, *, columns=None) -> None:
    with Session(w.owner_engine) as owner:
        commit_snapshot(
            owner,
            datatable_id=w.table_id,
            df=frame,
            schema_snapshot=columns or build_schema_snapshot(frame),
            idempotency_key=uuid.uuid4().hex,
        )
        owner.commit()


@pytest.fixture
def labels(world):
    """``world`` pointed at a table whose rows never carried a restriction."""
    with Session(world.owner_engine) as owner:
        table = DataTable(
            tenant_id=world.f.tenant,
            project_id=world.f.project,
            display_name="labels",
            pg_table_name=f"data_{world.f.project.hex[:8]}_{uuid.uuid4().hex[:8]}",
            columns=build_schema_snapshot(TRAINED),
            row_count=0,
            storage_format=world.storage_format,
        )
        owner.add(table)
        owner.commit()
        world.table_id = table.id
    _write(world, TRAINED)
    return world


def _run(w, case) -> dict:
    with w.as_viewer() as reader:
        return require_run(reader.session, reader.session.get(ModelRun, case.run))


def _refusal(w, case) -> HTTPException:
    with pytest.raises(HTTPException) as refused:
        _run(w, case)
    return refused.value


def _never_restricted(w, *tables) -> bool:
    with w.as_viewer() as reader:
        return reader.session.scalar(
            text("SELECT lodge_table_rows_never_restricted(:p,CAST(:t AS uuid[]))"),
            {"p": w.f.project, "t": [str(table) for table in tables or (w.table_id,)]},
        )


def _candidate(w, case) -> uuid.UUID:
    with w.as_viewer() as reader:
        run = reader.session.get(ModelRun, case.run)
        version = ModelVersion(
            model_id=case.model,
            project_id=w.f.project,
            tenant_id=w.f.tenant,
            version=1,
            state="candidate",
            runtime_kind="approved_custom",
            source_kind="training_run",
            training_run_id=run.id,
            artifact_key="bundle",
            artifact_sha256="a" * 64,
            artifact_size_bytes=1,
            manifest_key="manifest",
            manifest_sha256="b" * 64,
            environment_lock_key="environment",
            environment_lock_sha256="c" * 64,
            input_schema={},
            output_schema={},
            metrics_summary={},
            training_summary={},
            created_by=run.requested_by,
        )
        reader.session.add(version)
        reader.session.flush()
        capture_version(reader.session, version)
        reader.session.commit()
        return version.id


def test_a_trained_version_survives_edited_removed_and_added_labels(labels, monkeypatch):
    w = labels
    with model_case(w, monkeypatch, run_kind="train") as case:
        version = _candidate(w, case)
        _write(w, REVIEWED)
        assert _run(w, case)["captured"]
        with w.as_viewer() as reader:
            assert require_version(reader.session, reader.session.get(ModelVersion, version))
        # A further change, with a new column, still leaves it readable.
        _write(w, REVIEWED.assign(reviewer="someone"))
        assert _run(w, case)["captured"]


def test_a_later_table_restriction_still_governs_the_model(labels, monkeypatch):
    w = labels
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(w.f.dimension, frozenset({w.f.first}))})
    )
    with model_case(w, monkeypatch, run_kind="train") as case:
        _write(w, REVIEWED)
        assert _run(w, case)["captured"]
        with system(monkeypatch), Session(w.owner_engine) as owner:
            set_source_contributions(
                owner,
                w.f.project,
                source_kind="direct",
                source_id=uuid.uuid4(),
                contributions=[(AssetKind.DATATABLE, w.table_id, requirement)],
            )
            owner.commit()
        assert _refusal(w, case).status_code == 403
        w.grant(w.f.first)
        assert str(w.first) in _run(w, case)["read_tuples"]


@pytest.mark.parametrize("applied", [False, True])
def test_a_row_rule_on_the_table_ends_the_exemption(labels, monkeypatch, applied):
    """Once rows can be restricted, an original row without a current copy fails closed."""
    w = labels
    w.grant(w.f.first, w.f.second)
    with model_case(w, monkeypatch, run_kind="train") as case:
        _write(w, REVIEWED)
        assert _never_restricted(w)
        with system(monkeypatch), Session(w.owner_engine) as owner:
            rule = save_rule(owner, w, key="first", name="Later label rule")
            if applied:
                apply_table_row_rule(owner, w.f.project, rule, _progress(w, owner))
                complete_rule(owner, rule)
        assert not _never_restricted(w)
        assert _refusal(w, case).status_code == 409


@pytest.mark.parametrize("restricted", ["original", "current"])
def test_restricted_rows_on_either_side_are_never_open(labels, monkeypatch, restricted):
    w = labels
    w.grant(w.f.first, w.f.second)
    frames = {"original": TRAINED, "current": REVIEWED}
    frames[restricted] = frames[restricted].assign(**{TUPLE: str(w.first)})
    _write(w, frames["original"], columns=build_schema_snapshot(TRAINED))
    with model_case(w, monkeypatch, run_kind="train") as case:
        _write(w, frames["current"], columns=build_schema_snapshot(REVIEWED))
        assert not _never_restricted(w)
        refused = _refusal(w, case)
        assert refused.status_code == 409
        assert refused.detail["code"] == "model_input_evidence_missing"


def test_an_append_cannot_hide_earlier_restricted_rows(labels):
    """An append saves only its own columns, so the table's whole history is checked."""
    w = labels
    _write(w, TRAINED.assign(**{TUPLE: str(w.first)}), columns=build_schema_snapshot(TRAINED))
    added = _labels(("e", 5))
    with Session(w.owner_engine) as owner:
        commit_append(
            owner,
            datatable_id=w.table_id,
            df=added,
            schema_snapshot=build_schema_snapshot(added),
            idempotency_key="open-append",
        )
        owner.commit()
        # Without the per-file summaries, only the saved history can tell.
        owner.execute(
            text("UPDATE data_table_files SET metadata_json='{}' WHERE datatable_id=:t"),
            {"t": w.table_id},
        )
        owner.commit()
        names = {column["name"] for column in owner.get(DataTable, w.table_id).columns}
    assert TUPLE not in names
    assert not _never_restricted(w)


def test_a_restricted_branch_copy_closes_its_main_table(labels, monkeypatch):
    """Copies of one table share their restrictions, so they share this answer."""
    w = labels
    with system(monkeypatch), Session(w.owner_engine) as owner:
        branch = ProjectBranch(project_id=w.f.project, tenant_id=w.f.tenant, name="Label edits")
        owner.add(branch)
        owner.commit()
        with selected_branch_scope(branch.id):
            main = owner.get(DataTable, w.table_id)
            copy = require_branch_owned_table(owner, branch, main, action="change rows")
            owner.commit()
            assert copy.id != w.table_id
            assert _never_restricted(w)
            commit_snapshot(
                owner,
                datatable_id=copy.id,
                df=REVIEWED.assign(**{TUPLE: str(w.first)}),
                schema_snapshot=build_schema_snapshot(REVIEWED),
                idempotency_key="restricted-copy",
            )
            owner.commit()
    assert not _never_restricted(w)


def test_a_removed_input_column_still_fails_closed(labels, monkeypatch):
    """The column's current marking can no longer be checked."""
    w = labels
    with model_case(w, monkeypatch, run_kind="train") as case:
        _write(w, REVIEWED[["key"]])
        refused = _refusal(w, case)
        assert refused.status_code == 409
        assert refused.detail["code"] == "model_input_identity_unavailable"


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        pytest.param("data_table_transactions", "schema_snapshot", {}, id="unreadable-schema"),
        pytest.param(
            "data_table_transactions",
            "schema_snapshot",
            [{"name": INTERNAL_ACCESS_SOURCES_COLUMN}],
            id="signed-rows",
        ),
        pytest.param(
            "data_table_files", "metadata_json", {"access": {"tuples": ["x"]}}, id="restricted-file"
        ),
        pytest.param(
            "data_table_files", "metadata_json", {"access": {"tuples": None}}, id="unlisted"
        ),
        pytest.param("data_table_files", "metadata_json", {"recovered": True}, id="recovered"),
        pytest.param(
            "data_tables",
            "columns",
            [{"name": INTERNAL_ACCESS_SOURCES_COLUMN}],
            id="permanent-mark",
        ),
        pytest.param("data_tables", "columns", [{"name": TUPLE}], id="restricted-column"),
    ],
)
def test_any_sign_of_a_row_restriction_closes_the_table(labels, table, column, value):
    w = labels
    if table == "data_table_files" and w.storage_format == "iceberg":
        pytest.skip("Iceberg tables keep no file rows")
    assert _never_restricted(w)
    key = "id" if table == "data_tables" else "datatable_id"
    with Session(w.owner_engine) as owner:
        changed = owner.execute(
            text(f"UPDATE {table} SET {column}=CAST(:value AS jsonb) WHERE {key}=:t"),
            {"value": json.dumps(value), "t": w.table_id},
        )
        assert changed.rowcount
        owner.commit()
    assert not _never_restricted(w)


def test_a_row_rule_still_being_withdrawn_closes_the_table(labels):
    """The rule itself is gone, but its rows have not all been rewritten yet."""
    w = labels
    with Session(w.owner_engine) as owner:
        owner.execute(
            text(
                "INSERT INTO lodge_private.table_row_rule_targets"
                "(project_id,table_id,rule_id,applied_version,transaction_id) "
                "SELECT :p,id,:rule,1,live_transaction_id FROM data_tables WHERE id=:t"
            ),
            {"p": w.f.project, "t": w.table_id, "rule": uuid.uuid4()},
        )
        owner.commit()
    assert not _never_restricted(w)


def test_the_check_answers_only_for_a_reader_of_every_table(labels):
    w = labels
    assert _never_restricted(w)
    assert not _never_restricted(w, uuid.uuid4())
    assert not _never_restricted(w, w.table_id, uuid.uuid4())
    with w.as_viewer() as reader:
        assert not reader.session.scalar(
            text("SELECT lodge_table_rows_never_restricted(:p,'{}')"), {"p": w.f.project}
        )
    with Session(w.engine) as anonymous:
        assert not anonymous.scalar(
            text("SELECT lodge_table_rows_never_restricted(:p,ARRAY[CAST(:t AS uuid)])"),
            {"p": w.f.project, "t": w.table_id},
        )
