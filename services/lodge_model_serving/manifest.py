"""Shared manifest and Azure blob loading without model-framework imports."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse


class ServingConfigurationError(RuntimeError):
    """The immutable serving manifest or environment is invalid."""


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


@contextmanager
def _blob_client(url: str, *, managed_identity_client_id: str | None) -> Iterator[Any]:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or not parsed.path.strip("/"):
        raise ServingConfigurationError("Serving blob URL must be an absolute HTTPS URL")
    path = unquote(parsed.path.lstrip("/"))
    if "/" not in path:
        raise ServingConfigurationError("Serving blob URL must name a container and object")
    container, blob_name = path.split("/", 1)
    try:
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import BlobClient
    except ImportError as exc:
        raise ServingConfigurationError("Azure identity and blob SDKs are required") from exc
    with (
        DefaultAzureCredential(
            exclude_interactive_browser_credential=True,
            managed_identity_client_id=managed_identity_client_id,
        ) as credential,
        BlobClient(
            account_url=f"https://{parsed.hostname}",
            container_name=container,
            blob_name=blob_name,
            credential=credential,
        ) as client,
    ):
        yield client


def read_blob(url: str, *, managed_identity_client_id: str | None) -> bytes:
    with _blob_client(url, managed_identity_client_id=managed_identity_client_id) as client:
        return bytes(client.download_blob().readall())


def download_verified_blob(
    url: str,
    target: Path,
    *,
    managed_identity_client_id: str | None,
    expected_size: int,
    expected_sha256: str,
) -> None:
    """Download bounded parallel ranges to disk, then verify the complete file."""
    try:
        with _blob_client(url, managed_identity_client_id=managed_identity_client_id) as client:
            with target.open("w+b") as output:
                client.download_blob(max_concurrency=4).readinto(output)
                actual_size = output.seek(0, os.SEEK_END)
                output.seek(0)
                actual_hash = hashlib.file_digest(output, "sha256").hexdigest()
        if actual_size != expected_size or actual_hash != expected_sha256.lower():
            raise ServingConfigurationError(f"Artifact verification failed: {target.name}")
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def manifest_from_environment() -> tuple[bytes, dict[str, Any]]:
    local_path = os.environ.get("LODGE_MODEL_MANIFEST_FILE", "").strip()
    blob_url = os.environ.get("LODGE_MODEL_MANIFEST_URL", "").strip()
    if bool(local_path) == bool(blob_url):
        raise ServingConfigurationError(
            "Configure exactly one of LODGE_MODEL_MANIFEST_FILE or LODGE_MODEL_MANIFEST_URL"
        )
    payload = (
        Path(local_path).read_bytes()
        if local_path
        else read_blob(
            blob_url,
            managed_identity_client_id=os.environ.get("AZURE_CLIENT_ID") or None,
        )
    )
    expected = os.environ.get("LODGE_MODEL_MANIFEST_SHA256", "").strip().lower()
    if len(expected) != 64 or sha256_bytes(payload) != expected:
        raise ServingConfigurationError("Serving manifest hash verification failed")
    try:
        value = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ServingConfigurationError("Serving manifest is not valid JSON") from exc
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise ServingConfigurationError("Unsupported serving manifest schema")
    return payload, value
