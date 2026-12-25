"""Complete pinned specifications for managed model versions."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

MAX_SPEC_BYTES = 1_048_576


def canonical_hash(value: dict[str, Any]) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


class ManagedModelCard(BaseModel):
    risk_rating: Literal["low", "medium", "high", "critical"] = "medium"
    summary: str = Field(min_length=1)
    intended_uses: list[str]
    out_of_scope_uses: list[str]
    limitations: list[str]
    ethical_considerations: list[str]
    owners: list[str]
    review_notes: str = Field(min_length=1)
    tags: list[str]


class ManagedModelImport(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    description: str = Field(min_length=1)
    role: Literal["entity_extractor", "resolution_scorer", "entity_encoder"]
    served_model_id: str = Field(min_length=1, max_length=256)
    version: int = Field(ge=1)
    artifact_key: str = Field(min_length=1, max_length=1024)
    artifact_sha256: str
    runtime_identity_sha256: str
    artifact_size_bytes: int = Field(ge=1)
    manifest_key: str = Field(min_length=1, max_length=1024)
    manifest: dict[str, Any]
    environment_lock_key: str = Field(min_length=1, max_length=1024)
    environment_lock: dict[str, Any]
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    metrics_summary: dict[str, Any]
    render_version: int | None = Field(default=None, ge=1, le=7)
    card: ManagedModelCard

    @field_validator("artifact_sha256", "runtime_identity_sha256")
    @classmethod
    def _sha256(cls, value: str) -> str:
        normalized = value.strip().lower()
        if len(normalized) != 64 or any(char not in "0123456789abcdef" for char in normalized):
            raise ValueError("artifact_sha256 must be a lowercase SHA-256 digest")
        return normalized

    @field_validator("manifest", "environment_lock")
    @classmethod
    def _nonempty_object(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not value:
            raise ValueError("managed import evidence objects must not be empty")
        return value


def verified_spec(payload: bytes, expected_sha256: str) -> ManagedModelImport:
    """Check the operator's independent byte pin before parsing supplied values."""
    if len(payload) > MAX_SPEC_BYTES:
        raise ValueError("Managed specification exceeds 1 MiB")
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ValueError("Specify a lowercase SHA-256 pin from the independent source")
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise ValueError("Managed specification does not match its independent SHA-256 pin")
    return ManagedModelImport.model_validate_json(payload)


def registration_evidence(payload: bytes, *, source: str, model_version: int, channel: str) -> dict:
    return {
        "specification": payload.decode("utf-8"),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "source": source,
        "vendor_version": ManagedModelImport.model_validate_json(payload).version,
        "model_version": model_version,
        "channel": channel,
    }


def spec_for_version(version: Any) -> ManagedModelImport:
    """Read only the complete version specification bound by its original receipt."""
    evidence = (version.training_summary or {}).get("managed_registration")
    if not isinstance(evidence, dict) or not isinstance(evidence.get("specification"), str):
        raise ValueError(
            "Register a newly reviewed managed version from an independently pinned specification"
        )
    spec = verified_spec(evidence["specification"].encode(), evidence.get("sha256", ""))
    expected = {
        "source_kind": "managed_import",
        "runtime_kind": "approved_custom",
        "artifact_key": spec.artifact_key,
        "artifact_sha256": spec.artifact_sha256,
        "artifact_size_bytes": spec.artifact_size_bytes,
        "manifest_key": spec.manifest_key,
        "manifest_sha256": canonical_hash(spec.manifest),
        "environment_lock_key": spec.environment_lock_key,
        "environment_lock_sha256": canonical_hash(spec.environment_lock),
        "input_schema": spec.input_schema,
        "output_schema": spec.output_schema,
        "metrics_summary": spec.metrics_summary,
    }
    if evidence.get("model_version") != version.version or any(
        getattr(version, key) != value for key, value in expected.items()
    ):
        raise ValueError("Managed version differs from its reviewed specification")
    return spec
