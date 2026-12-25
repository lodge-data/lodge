"""Recovery reads a bounded immutable Parquet snapshot without rematerializing."""
# ruff: noqa: F811

from dataclasses import replace

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.tables.identity_files import DataTableIdentityFileIndex as Coverage
from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
    RecoveryReadLimit,
)
from backend.tests.integration.ontology.test_identity_file_publication import (
    builder,
    native_case,  # noqa: F401
    physical,  # noqa: F401
)

pytestmark = pytest.mark.integration


def ready(session, physical):
    table, _, file, batch, _ = physical
    index = builder(session, physical)
    try:
        index.observe(file, 0, batch, batch.num_rows, batch.schema)
        index.publish()
        session.commit()
    finally:
        index.close()
    return dict(
        table=table,
        transaction_id=table.live_transaction_id,
        identities=[{"account_id": "A"}],
        columns=["record_id", "observed_at"],
        check_cancel=lambda: None,
        audit={},
    )


def snapshot_args(session, physical):
    args = ready(session, physical)
    args.pop("identities")
    args["columns"] = ["account_id", "record_id", "observed_at"]
    args["limits"] = RecoveryReadLimit()
    return args


@pytest.mark.parametrize("local", [False, True])
def test_snapshot_reads_complete_projected_source_without_requiring_identity_index(
    db_session, physical, tmp_path, local
):
    from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
        iter_bounded_source_batches,
    )

    args = snapshot_args(db_session, physical)
    if local:
        args.update(local_file=tmp_path / "source.parquet", max_local_bytes=64 * 1024 * 1024)
    db_session.delete(db_session.exec(select(Coverage)).one())
    db_session.commit()
    batches = list(iter_bounded_source_batches(db_session, **args))
    assert len(batches) == 1
    assert batches[0].schema.names == args["columns"]
    assert {row["record_id"] for row in batches[0].to_pylist()} == {"one", "two"}
    assert args["audit"]["complete"] and args["audit"]["decoded_rows"] == 2
    assert db_session.exec(select(Coverage)).all() == []
    assert not db_session.dirty


@pytest.mark.parametrize("damage", ["rows", "bytes", "column", "physical", "deletion"])
@pytest.mark.parametrize("local", [False, True])
def test_snapshot_refuses_over_budget_or_incomplete_catalog(
    db_session, physical, damage, tmp_path, local
):
    from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
        iter_bounded_source_batches,
    )

    args = snapshot_args(db_session, physical)
    if local:
        args.update(local_file=tmp_path / "source.parquet", max_local_bytes=64 * 1024 * 1024)
    file = physical[2]
    if damage == "rows":
        args["limits"] = replace(args["limits"], decoded_rows=1)
    elif damage == "bytes":
        args["limits"] = replace(args["limits"], downloaded_bytes=1)
    elif damage == "column":
        args["columns"].append("missing-column")
    elif damage == "physical":
        file.row_count = 1
        db_session.add(file)
    else:
        file.content = "delete"
        db_session.add(file)
    db_session.commit()
    with pytest.raises(ValueError):
        list(iter_bounded_source_batches(db_session, **args))
    assert not args["audit"]["complete"]
    assert not (tmp_path / "source.parquet").exists()


@pytest.mark.parametrize("interruption", ["close", "source", "cancel", "catalog"])
@pytest.mark.parametrize("local", [False, True])
def test_snapshot_incomplete_consumption_never_certifies(
    db_session, physical, interruption, tmp_path, local
):
    from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
        iter_bounded_source_batches,
    )

    args = snapshot_args(db_session, physical)
    if local:
        args.update(local_file=tmp_path / "source.parquet", max_local_bytes=64 * 1024 * 1024)
    cancelled = False

    def check():
        if cancelled:
            raise RuntimeError("cancelled")

    args["check_cancel"] = check
    batches = iter_bounded_source_batches(db_session, **args)
    next(batches)
    if interruption == "close":
        batches.close()
    else:
        if interruption == "source":
            args["table"].live_transaction_id = None
            db_session.add(args["table"])
        elif interruption == "catalog":
            with Session(db_session.get_bind()) as other:
                other.execute(
                    text("UPDATE data_table_files SET size_bytes=size_bytes+1 WHERE id=:id"),
                    {"id": physical[2].id},
                )
                other.commit()
        else:
            cancelled = True
        db_session.commit()
        with pytest.raises((ValueError, RuntimeError)):
            list(batches)
    assert not args["audit"]["complete"]
    assert not (tmp_path / "source.parquet").exists()


@pytest.mark.parametrize("local", [False, True])
def test_snapshot_cleanup_failure_cannot_publish_complete(
    db_session, physical, monkeypatch, tmp_path, local
):
    from backend.modules.ontology.tabular_mapping.materialization import recovery_source

    args = snapshot_args(db_session, physical)
    if local:
        args.update(local_file=tmp_path / "source.parquet", max_local_bytes=64 * 1024 * 1024)
    close = recovery_source.ChangeRows.close

    def failed_close(reader):
        close(reader)
        raise RuntimeError("storage cleanup failed")

    monkeypatch.setattr(recovery_source.ChangeRows, "close", failed_close)
    with pytest.raises(RuntimeError, match="storage cleanup failed"):
        list(recovery_source.iter_bounded_source_batches(db_session, **args))
    assert not args["audit"]["complete"]
    assert not (tmp_path / "source.parquet").exists()


def test_source_uses_range_reader_when_reserved_download_slot_is_too_small(
    db_session, physical, tmp_path
):
    from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
        iter_bounded_source_batches,
    )

    args = snapshot_args(db_session, physical)
    args.update(local_file=tmp_path / "source.parquet", max_local_bytes=1)
    assert sum(batch.num_rows for batch in iter_bounded_source_batches(db_session, **args)) == 2
    assert args["audit"]["complete"]
    assert not args["local_file"].exists()


@pytest.mark.parametrize("failure", ["capacity", "cancel"])
def test_whole_source_download_checks_each_write_and_removes_partial_file(
    tmp_path, monkeypatch, failure
):
    from types import SimpleNamespace

    from backend.modules.ontology.tabular_mapping.materialization import recovery_source

    cancelled = False

    def check():
        if cancelled:
            raise RuntimeError("cancelled during download")

    def download(key, destination):
        nonlocal cancelled
        destination.write(b"12345678")
        cancelled = failure == "cancel"
        destination.write(b"9")

    monkeypatch.setattr(
        recovery_source, "_get_backend", lambda: SimpleNamespace(download_to=download)
    )
    reader = SimpleNamespace(downloaded_bytes=0)
    path = tmp_path / "source.parquet"
    with pytest.raises((ValueError, RuntimeError), match="capacity|cancelled"):
        with recovery_source._snapshot_parquet(reader, "source", 8, path, 8, check):
            pytest.fail("Partial or oversized downloads cannot be consumed")
    assert reader.downloaded_bytes == 8
    assert not path.exists()
