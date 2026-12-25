"""Object-storage wiring for the Iceberg warehouse.

Builds the PyIceberg ``warehouse`` location + FileIO properties from Lodge's
object-storage settings. Iceberg reads/writes the warehouse DIRECTLY via
PyIceberg's native Arrow IO, with Lodge admission at each IO boundary.
Warehouse files retain their standard Parquet/Avro representation rather
than passing through application-layer encryption: an external Parquet reader
cannot run bytes back through Lodge's Fernet ``EncryptingBackend``, and direct
reads are a stated future goal. See ``config_platform`` for the at-rest
encryption posture (bucket-default SSE on S3; disk encryption on local FS).
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING
from urllib.parse import urlparse

if TYPE_CHECKING:
    from backend.config import Settings

# Pin the metered native Arrow implementation. ``fsspec`` is also installed
# (a PyIceberg transitive dep), so without this PyIceberg could pick a
# different FileIO depending on import order; pinning keeps local, S3, and
# Azure behaviour deterministic across environments.
PYARROW_FILE_IO = "backend.core.tables.iceberg.metered_fileio.WarehouseFileIO"


class IcebergStorageConfigError(RuntimeError):
    """Raised when the object-storage settings can't produce a usable Iceberg
    warehouse location (e.g. S3 backend with no bucket). Surfaced at catalog
    construction so operators get an actionable message, not a deep PyIceberg
    stack trace on the first write."""


def warehouse_location(cfg: "Settings") -> str:
    """Root location for the Iceberg warehouse, as a scheme-qualified URI so
    PyIceberg selects the right FileIO (``s3://`` vs ``file://``)."""
    prefix = (cfg.iceberg_warehouse_prefix or "iceberg").strip("/")
    # Defense-in-depth: the prefix is operator config but is joined into a
    # local filesystem path, where a ``..`` segment could escape the storage
    # root. Reject it (parity with ObjectStorageBackend's key validation).
    if any(segment == ".." for segment in prefix.split("/")):
        raise IcebergStorageConfigError(
            f"iceberg_warehouse_prefix must not contain '..' segments: "
            f"{cfg.iceberg_warehouse_prefix!r}"
        )
    backend = cfg.object_storage_backend
    if backend == "s3":
        bucket = (cfg.object_storage_s3_bucket or "").strip()
        if not bucket:
            raise IcebergStorageConfigError(
                "S3 object storage requires object_storage_s3_bucket to root the Iceberg warehouse"
            )
        return f"s3://{bucket}/{prefix}" if prefix else f"s3://{bucket}"
    if backend == "azure":
        container = (cfg.object_storage_azure_container or "").strip()
        if not container:
            raise IcebergStorageConfigError(
                "Azure object storage requires object_storage_azure_container "
                "to root the Iceberg warehouse"
            )
        # PyIceberg's PyArrowFileIO parses the URI into an Azure filesystem
        # path. The account is supplied separately through adls.account-name,
        # so the URI's authority is exactly the container name.
        return f"abfss://{container}/{prefix}" if prefix else f"abfss://{container}"
    if backend == "local":
        root = cfg.object_storage_local_root or cfg.storage_root
        abspath = os.path.abspath(root)
        full = os.path.join(abspath, prefix) if prefix else abspath
        # abspath is rooted at "/", so f"file://{full}" yields the canonical
        # three-slash form (file:///abs/path).
        return f"file://{full}"
    raise IcebergStorageConfigError(
        f"Unsupported object_storage_backend {backend!r} for Iceberg; "
        "expected 'local', 's3', or 'azure'"
    )


def build_catalog_properties(cfg: "Settings") -> dict[str, str]:
    """Build PyIceberg FileIO properties for Lodge's active object store.

    Static S3/Azure credentials mirror the object backend when configured.
    Empty credentials use the cloud SDK's ambient identity chain, matching the
    ordinary Lodge object-storage backend.
    """
    warehouse = warehouse_location(cfg)
    prefix = (cfg.iceberg_warehouse_prefix or "iceberg").strip("/")
    props: dict[str, str] = {
        "py-io-impl": PYARROW_FILE_IO,
        "warehouse": warehouse,
        "lodge.object-root": warehouse.removesuffix("/" + prefix),
        "lodge.tenant-storage-scoped": str(cfg.object_storage_tenant_scoped).lower(),
    }
    if cfg.default_max_storage_gb is not None:
        props["lodge.deployment-max-storage-bytes"] = str(cfg.default_max_storage_gb * 1024**3)
    if cfg.object_storage_backend == "s3":
        if cfg.object_storage_s3_endpoint_url:
            props["s3.endpoint"] = cfg.object_storage_s3_endpoint_url
        if cfg.object_storage_s3_region:
            props["s3.region"] = cfg.object_storage_s3_region
        if cfg.object_storage_s3_access_key_id:
            props["s3.access-key-id"] = cfg.object_storage_s3_access_key_id
        if cfg.object_storage_s3_secret_access_key:
            props["s3.secret-access-key"] = cfg.object_storage_s3_secret_access_key
    elif cfg.object_storage_backend == "azure":
        connection = _connection_string_values(cfg.object_storage_azure_connection_string)
        account_name = connection.get("accountname") or _azure_account_name(
            cfg.object_storage_azure_account_url
        )
        if not account_name:
            raise IcebergStorageConfigError(
                "Azure Iceberg storage requires an account name in "
                "object_storage_azure_account_url or the connection string"
            )
        props["adls.account-name"] = account_name
        if account_key := connection.get("accountkey"):
            props["adls.account-key"] = account_key
        elif sas_token := connection.get("sharedaccesssignature"):
            props["adls.sas-token"] = sas_token.lstrip("?")
    return props


def _connection_string_values(value: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for segment in (value or "").split(";"):
        key, separator, item = segment.partition("=")
        if separator and key.strip():
            parsed[key.strip().lower()] = item.strip()
    return parsed


def _azure_account_name(account_url: str) -> str:
    hostname = urlparse((account_url or "").strip()).hostname or ""
    return hostname.split(".", 1)[0]
