"""Canonical bounded provenance envelope.

The envelope is the common JSON contract processing surfaces attach to
lineage edges and materialization events. It intentionally references
assets, locators, source versions, emitters, and run/code identifiers;
it never copies raw source payloads into provenance metadata.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from backend.models.assets.edges import (
    EMITTER_KIND_SYSTEM,
    EMITTER_KINDS,
    EmitterEnvelope,
)
from backend.modules.asset_locators import validate_asset_locator
from backend.modules.assets import AssetKind
from backend.modules.provenance.policy_taint import sanitize_policy_taint_entry

PROVENANCE_ENVELOPE_SCHEMA = "lodge.provenance.envelope.v1"
PROVENANCE_ENVELOPE_KEY = "provenance_envelope"

MAX_PROVENANCE_ENVELOPE_BYTES = 16 * 1024
MAX_PROVENANCE_ASSET_REFS = 100
MAX_PROVENANCE_SOURCE_VERSIONS = 100
MAX_PROVENANCE_POLICY_TAINT = 100
MAX_PROVENANCE_STRING_CHARS = 512
MAX_FAILURE_SUMMARY_CHARS = 1024

PROVENANCE_STATUSES = frozenset({"succeeded", "failed", "partial", "skipped"})


class ProvenanceValidationError(ValueError):
    """Raised when a provenance envelope cannot be represented safely."""


class ProvenanceEnvelopeTooLargeError(ProvenanceValidationError):
    """Raised when the canonical envelope exceeds the per-row byte cap."""


@dataclass(frozen=True)
class ProvenanceAssetRef:
    kind: AssetKind
    id: uuid.UUID
    locator: Optional[dict[str, Any]] = None

    def to_json(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "kind": self.kind.value,
            "id": str(self.id),
        }
        if self.locator is not None:
            payload["locator"] = self.locator
        return payload


@dataclass(frozen=True)
class ProvenanceSourceVersion:
    kind: str
    id: str
    version: Optional[str] = None
    snapshot_id: Optional[str] = None
    emitted_at: Optional[datetime] = None

    def to_json(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "kind": _bounded_string(self.kind, role="source_versions.kind"),
            "id": _bounded_string(self.id, role="source_versions.id"),
        }
        if self.version is not None:
            payload["version"] = _bounded_string(self.version, role="source_versions.version")
        if self.snapshot_id is not None:
            payload["snapshot_id"] = _bounded_string(
                self.snapshot_id, role="source_versions.snapshot_id"
            )
        if self.emitted_at is not None:
            payload["emitted_at"] = _isoformat(self.emitted_at)
        return payload


def provenance_asset_ref(
    kind: AssetKind,
    asset_id: uuid.UUID,
    *,
    locator: Optional[dict[str, Any]] = None,
    role: str = "asset",
) -> ProvenanceAssetRef:
    """Build an asset reference with kind-specific locator validation."""

    return ProvenanceAssetRef(
        kind=kind,
        id=asset_id,
        locator=validate_asset_locator(kind, locator, role=f"{role}.locator"),
    )


def provenance_source_version(
    *,
    kind: str,
    id: str,
    version: Optional[str] = None,
    snapshot_id: Optional[str] = None,
    emitted_at: Optional[datetime] = None,
) -> ProvenanceSourceVersion:
    """Build a bounded reference to a source version or snapshot."""

    return ProvenanceSourceVersion(
        kind=kind,
        id=id,
        version=version,
        snapshot_id=snapshot_id,
        emitted_at=emitted_at,
    )


def build_provenance_envelope(
    *,
    input_assets: Iterable[ProvenanceAssetRef],
    output_assets: Iterable[ProvenanceAssetRef],
    tenant_id: Optional[uuid.UUID] = None,
    project_id: Optional[uuid.UUID] = None,
    emitter: Optional[EmitterEnvelope] = None,
    run_id: Optional[uuid.UUID] = None,
    source_versions: Iterable[ProvenanceSourceVersion] = (),
    policy_taint: Iterable[dict[str, Any]] = (),
    input_assets_omitted_count: int = 0,
    code_hash: Optional[str] = None,
    config_hash: Optional[str] = None,
    occurred_at: Optional[datetime] = None,
    status: str = "succeeded",
    failure_summary: Optional[str] = None,
) -> dict[str, Any]:
    """Return the canonical JSON-ready provenance envelope.

    Callers should pass references and identifiers only. Raw source rows,
    prompt text, document content, API responses, or user payloads do not
    belong in this envelope; keep those in their existing authorized
    storage surfaces and cite them through asset refs + locators.
    """

    inputs = list(input_assets)
    outputs = list(output_assets)
    versions = list(source_versions)
    taint = _bounded_policy_taint(policy_taint)
    _validate_ref_counts(inputs, outputs, versions)
    _validate_policy_taint(taint)
    _validate_omitted_count(input_assets_omitted_count)
    _validate_status(status)

    if emitter is None:
        emitter = EmitterEnvelope()
    effective_run_id = run_id or emitter.run_id

    payload: dict[str, Any] = {
        "schema": PROVENANCE_ENVELOPE_SCHEMA,
        "occurred_at": _isoformat(occurred_at or _now()),
        "status": status,
        "input_assets": [ref.to_json() for ref in inputs],
        "output_assets": [ref.to_json() for ref in outputs],
        "emitter": _emitter_payload(emitter),
    }
    if tenant_id is not None:
        payload["tenant_id"] = str(tenant_id)
    if project_id is not None:
        payload["project_id"] = str(project_id)
    if emitter.user_id is not None:
        payload["actor"] = {"user_id": str(emitter.user_id)}
    if effective_run_id is not None:
        payload["processing_run"] = {"id": str(effective_run_id)}
    if versions:
        payload["source_versions"] = [version.to_json() for version in versions]
    if taint:
        payload["policy_taint"] = taint
    if input_assets_omitted_count:
        payload["input_assets_omitted_count"] = input_assets_omitted_count
    code_payload = _code_payload(code_hash=code_hash, config_hash=config_hash)
    if code_payload:
        payload["code"] = code_payload
    if failure_summary is not None:
        payload["failure_summary"] = _bounded_string(
            failure_summary.replace("\n", " "),
            role="failure_summary",
            max_chars=MAX_FAILURE_SUMMARY_CHARS,
        )

    return _fit_envelope_size(payload)


def attach_provenance_envelope(
    metadata: Optional[dict[str, Any]],
    envelope: dict[str, Any],
) -> dict[str, Any]:
    """Attach ``envelope`` to a fresh metadata dict.

    Caller-supplied metadata is preserved, but any caller-supplied
    provenance envelope is replaced with the canonical server-built
    one so producers cannot spoof provenance fields.
    """

    _assert_envelope_size(envelope)
    merged = dict(metadata) if metadata else {}
    merged[PROVENANCE_ENVELOPE_KEY] = envelope
    return merged


def _validate_ref_counts(
    inputs: list[ProvenanceAssetRef],
    outputs: list[ProvenanceAssetRef],
    versions: list[ProvenanceSourceVersion],
) -> None:
    if not outputs:
        raise ProvenanceValidationError("provenance envelope requires at least one output asset")
    if len(inputs) + len(outputs) > MAX_PROVENANCE_ASSET_REFS:
        raise ProvenanceValidationError(
            f"provenance envelope asset references exceed {MAX_PROVENANCE_ASSET_REFS}"
        )
    if len(versions) > MAX_PROVENANCE_SOURCE_VERSIONS:
        raise ProvenanceValidationError(
            f"provenance source versions exceed {MAX_PROVENANCE_SOURCE_VERSIONS}"
        )


def _validate_policy_taint(taint: list[dict[str, Any]]) -> None:
    if len(taint) > MAX_PROVENANCE_POLICY_TAINT:
        raise ProvenanceValidationError(
            f"provenance policy taint entries exceed {MAX_PROVENANCE_POLICY_TAINT}"
        )


def _bounded_policy_taint(policy_taint: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    taint: list[dict[str, Any]] = []
    for item in policy_taint:
        if not isinstance(item, dict):
            raise ProvenanceValidationError("policy_taint entries must be objects")
        safe_item = sanitize_policy_taint_entry(item)
        if safe_item:
            taint.append(_bounded_mapping(safe_item, role="policy_taint"))
    return taint


def _validate_status(status: str) -> None:
    if status not in PROVENANCE_STATUSES:
        raise ProvenanceValidationError(
            f"unknown provenance status {status!r}; allowed: {sorted(PROVENANCE_STATUSES)}"
        )


def _validate_omitted_count(count: int) -> None:
    if count < 0:
        raise ProvenanceValidationError("input_assets_omitted_count must be non-negative")


def _emitter_payload(emitter: EmitterEnvelope) -> dict[str, Any]:
    emitter_kind = emitter.emitter_kind or EMITTER_KIND_SYSTEM
    if emitter_kind not in EMITTER_KINDS:
        raise ProvenanceValidationError(f"unknown emitter kind {emitter_kind!r}")
    payload: dict[str, Any] = {"kind": emitter_kind}
    if emitter.model_id is not None:
        payload["model_id"] = _bounded_string(emitter.model_id, role="emitter.model_id")
    if emitter.conversation_id is not None:
        payload["conversation_id"] = str(emitter.conversation_id)
    if emitter.tool_name is not None:
        payload["tool_name"] = _bounded_string(emitter.tool_name, role="emitter.tool_name")
    if emitter.turn_index is not None:
        if emitter.turn_index < 0:
            raise ProvenanceValidationError("emitter.turn_index must be non-negative")
        payload["turn_index"] = emitter.turn_index
    return payload


def _code_payload(
    *,
    code_hash: Optional[str],
    config_hash: Optional[str],
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if code_hash is not None:
        payload["code_hash"] = _bounded_string(code_hash, role="code.code_hash")
    if config_hash is not None:
        payload["config_hash"] = _bounded_string(config_hash, role="code.config_hash")
    return payload


def _bounded_string(
    value: str,
    *,
    role: str,
    max_chars: int = MAX_PROVENANCE_STRING_CHARS,
) -> str:
    if not isinstance(value, str) or not value:
        raise ProvenanceValidationError(f"{role} must be a non-empty string")
    if len(value) > max_chars:
        raise ProvenanceValidationError(f"{role} exceeds {max_chars} characters")
    return value


def _bounded_mapping(value: dict[str, Any], *, role: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ProvenanceValidationError(f"{role} entries must be objects")
    out: dict[str, Any] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not key:
            raise ProvenanceValidationError(f"{role} keys must be non-empty strings")
        if len(key) > MAX_PROVENANCE_STRING_CHARS:
            raise ProvenanceValidationError(
                f"{role} key exceeds {MAX_PROVENANCE_STRING_CHARS} characters"
            )
        out[key] = _bounded_json_value(item, role=f"{role}.{key}", depth=0)
    return out


def _bounded_json_value(value: Any, *, role: str, depth: int) -> Any:
    if depth > 4:
        raise ProvenanceValidationError(f"{role} exceeds maximum nesting depth")
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, str):
        return _bounded_string(value, role=role)
    if isinstance(value, list):
        if len(value) > 50:
            raise ProvenanceValidationError(f"{role} exceeds 50 items")
        return [_bounded_json_value(item, role=f"{role}[]", depth=depth + 1) for item in value]
    if isinstance(value, dict):
        return {
            _bounded_string(str(key), role=f"{role}.key"): _bounded_json_value(
                item,
                role=f"{role}.{key}",
                depth=depth + 1,
            )
            for key, item in value.items()
        }
    raise ProvenanceValidationError(f"{role} must be JSON serializable")


def _assert_envelope_size(payload: dict[str, Any]) -> None:
    size = _envelope_size(payload)
    if size > MAX_PROVENANCE_ENVELOPE_BYTES:
        raise ProvenanceEnvelopeTooLargeError(
            f"provenance envelope is {size} bytes; maximum is {MAX_PROVENANCE_ENVELOPE_BYTES}"
        )


def _fit_envelope_size(payload: dict[str, Any]) -> dict[str, Any]:
    """Compact optional high-cardinality fields until the envelope fits.

    Provenance must remain durable even when a fan-in transform has many
    upstream inputs with verbose locators. Inputs are references, not raw
    source data, so keeping a bounded prefix plus an omitted count preserves
    the audit trail shape without dropping the materialization event.
    """

    if _envelope_size(payload) <= MAX_PROVENANCE_ENVELOPE_BYTES:
        return payload

    compacted = dict(payload)
    raw_inputs = compacted.get("input_assets")
    if isinstance(raw_inputs, list) and raw_inputs:
        _omit_ref_locators(
            compacted,
            "input_assets",
            "input_asset_locators_omitted_count",
        )

    raw_outputs = compacted.get("output_assets")
    if (
        isinstance(raw_outputs, list)
        and raw_outputs
        and _envelope_size(compacted) > MAX_PROVENANCE_ENVELOPE_BYTES
    ):
        _omit_ref_locators(
            compacted,
            "output_assets",
            "output_asset_locators_omitted_count",
        )

    raw_inputs = compacted.get("input_assets")
    if isinstance(raw_inputs, list) and raw_inputs:
        omitted = int(compacted.get("input_assets_omitted_count") or 0)
        inputs = list(raw_inputs)
        while inputs and _envelope_size(compacted) > MAX_PROVENANCE_ENVELOPE_BYTES:
            inputs.pop()
            omitted += 1
            compacted["input_assets"] = inputs
            compacted["input_assets_omitted_count"] = omitted

    raw_versions = compacted.get("source_versions")
    if (
        isinstance(raw_versions, list)
        and raw_versions
        and _envelope_size(compacted) > MAX_PROVENANCE_ENVELOPE_BYTES
    ):
        omitted = int(compacted.get("source_versions_omitted_count") or 0)
        versions = list(raw_versions)
        while versions and _envelope_size(compacted) > MAX_PROVENANCE_ENVELOPE_BYTES:
            versions.pop()
            omitted += 1
            compacted["source_versions"] = versions
            compacted["source_versions_omitted_count"] = omitted

    raw_taint = compacted.get("policy_taint")
    if (
        isinstance(raw_taint, list)
        and raw_taint
        and _envelope_size(compacted) > MAX_PROVENANCE_ENVELOPE_BYTES
    ):
        omitted = int(compacted.get("policy_taint_omitted_count") or 0)
        taint = list(raw_taint)
        while taint and _envelope_size(compacted) > MAX_PROVENANCE_ENVELOPE_BYTES:
            taint.pop()
            omitted += 1
            compacted["policy_taint"] = taint
            compacted["policy_taint_omitted_count"] = omitted

    _assert_envelope_size(compacted)
    return compacted


def _omit_ref_locators(
    payload: dict[str, Any],
    refs_key: str,
    omitted_count_key: str,
) -> None:
    refs = payload.get(refs_key)
    if not isinstance(refs, list):
        return

    omitted = int(payload.get(omitted_count_key) or 0)
    compacted_refs: list[Any] = []
    changed = False
    for ref in refs:
        if not isinstance(ref, dict) or "locator" not in ref:
            compacted_refs.append(ref)
            continue
        compacted_ref = dict(ref)
        compacted_ref.pop("locator", None)
        compacted_refs.append(compacted_ref)
        omitted += 1
        changed = True

    if changed:
        payload[refs_key] = compacted_refs
        payload[omitted_count_key] = omitted


def _envelope_size(payload: dict[str, Any]) -> int:
    try:
        return len(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise ProvenanceValidationError("provenance envelope must be JSON serializable") from exc


def _isoformat(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _now() -> datetime:
    return datetime.now(timezone.utc)
