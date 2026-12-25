"""Stage immutable Lodge model inputs into an Azure ML datastore."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from sqlmodel import Session

from backend.core.tables.duckdb import write_datatable_parquet
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.object_storage import AzureBlobBackend, ObjectStorageBackend


class ModelStagingConfigurationError(RuntimeError):
    """The dedicated Azure ML staging datastore is not configured."""


class ModelInputStagingError(RuntimeError):
    """An admitted input snapshot cannot be exported exactly as admitted."""


def azure_ml_staging_backend(settings: Any) -> AzureBlobBackend:
    required = {
        "model_azure_staging_container": settings.model_azure_staging_container,
        "model_azure_staging_datastore": settings.model_azure_staging_datastore,
    }
    if not settings.model_azure_staging_connection_string:
        required["model_azure_staging_account_url"] = settings.model_azure_staging_account_url
    missing = sorted(name for name, value in required.items() if not str(value).strip())
    if missing:
        raise ModelStagingConfigurationError(
            f"Missing Azure ML staging settings: {', '.join(missing)}"
        )
    return AzureBlobBackend(
        settings.model_azure_staging_container,
        account_url=settings.model_azure_staging_account_url or None,
        connection_string=settings.model_azure_staging_connection_string or None,
    )


def datastore_uri(datastore_name: str, key: str) -> str:
    return f"azureml://datastores/{datastore_name}/paths/{key}"


def export_input(session: Session, binding: dict[str, Any], dest: Path) -> None:
    """Write the full table as of the admitted transaction to ``dest``.

    A transaction's own blob is not the table for every engine: an append or
    upsert blob holds only its delta, and an Iceberg reference is not an object
    key. Exporting the file set pinned at the transaction serves every storage
    format and yields exactly the admitted rows.
    """

    table = session.get(DataTable, uuid.UUID(binding["table_id"]))
    transaction = session.get(DataTableTransaction, uuid.UUID(binding["transaction_id"]))
    if table is None or transaction is None or transaction.datatable_id != table.id:
        raise ModelInputStagingError(
            f"Admitted input {binding['role']!r} snapshot no longer exists"
        )
    stats = write_datatable_parquet(session, table, dest, transaction_id=transaction.id)
    expected = binding.get("row_count")
    if expected is not None and stats.rows != expected:
        raise ModelInputStagingError(
            f"Input {binding['role']!r} exported {stats.rows} rows; "
            f"the admitted snapshot has {expected}"
        )


def stage_run_inputs(
    session: Session,
    *,
    run_id: str,
    run_spec: dict[str, Any],
    destination: ObjectStorageBackend,
    datastore_name: str,
) -> tuple[str, dict[str, str], str]:
    """Export each admitted table snapshot as Parquet and write the Azure manifest."""

    staged_spec = json.loads(json.dumps(run_spec))
    input_uris: dict[str, str] = {}
    for binding in staged_spec["inputs"]:
        role = binding["role"]
        destination_key = f"runs/{run_id}/inputs/{role}-{binding['transaction_id']}.parquet"
        with TemporaryDirectory(prefix="lodge-model-input-") as tmp:
            path = Path(tmp) / "input.parquet"
            export_input(session, binding, path)
            with path.open("rb") as handle:
                destination.put(destination_key, handle, content_type="application/x-parquet")
        input_uri = datastore_uri(datastore_name, destination_key)
        binding["azure_ml_uri"] = input_uri
        input_uris[role] = input_uri
    manifest_key = f"runs/{run_id}/manifest.json"
    destination.put(
        manifest_key,
        json.dumps(staged_spec, sort_keys=True, separators=(",", ":")).encode("utf-8"),
        content_type="application/json",
    )
    output_key = f"runs/{run_id}/outputs"
    return (
        datastore_uri(datastore_name, manifest_key),
        input_uris,
        datastore_uri(datastore_name, output_key),
    )
