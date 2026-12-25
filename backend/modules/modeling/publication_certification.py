"""Verify complete qualification artifacts before a platform identity becomes callable."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from backend.modules.modeling.managed_specs import ManagedModelImport, canonical_hash


class EvidenceReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_id: uuid.UUID
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class PublicationEvidence(BaseModel):
    """References full retained reports; the API never accepts caller-supplied pass flags."""

    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["lodge.platform-model-certification.v1"]
    identity: dict[str, str]
    security: EvidenceReference | None = None
    full_context: EvidenceReference | None = None
    provider_protocol: EvidenceReference | None = None
    quality: EvidenceReference | None = None
    # An operator can accept measured M3 precision for this exact evidence bundle.
    # The original evaluation remains complete and all other gates still apply.
    accept_automatic_precision_shortfall: StrictBool = False
    accept_m1_quality: StrictBool = False


def _document(read: Callable[[EvidenceReference], bytes], ref: EvidenceReference) -> dict[str, Any]:
    payload = read(ref)
    if hashlib.sha256(payload).hexdigest() != ref.sha256:
        raise ValueError("Certification evidence failed content verification")
    value = json.loads(payload)
    if not isinstance(value, dict):
        raise ValueError("Certification evidence must be a complete object")
    return value


def verify_publication_evidence(
    read: Callable[[EvidenceReference], bytes],
    reference: EvidenceReference,
    *,
    spec: ManagedModelImport,
    image: str,
    provider_deployment_id: str,
    provider_version_id: str,
    provider_revision: str,
    provider_resource_id: str,
    provider_footprint_sha256: str,
    checkpoint=None,
) -> dict[str, Any]:
    """An explicit false gate stays unavailable; missing or mismatched evidence is rejected."""
    evidence = PublicationEvidence.model_validate(_document(read, reference))
    expected = {
        "artifact_sha256": spec.artifact_sha256,
        "manifest_sha256": canonical_hash(spec.manifest),
        "environment_lock_sha256": canonical_hash(spec.environment_lock),
        "runtime_identity_sha256": spec.runtime_identity_sha256,
        "served_model_id": spec.served_model_id,
        "image": image,
        "deployment_id": provider_deployment_id,
        "model_version_id": provider_version_id,
        "provider_revision": provider_revision,
        "resource_id": provider_resource_id,
        "provider_footprint_sha256": provider_footprint_sha256,
    }
    if evidence.identity != expected or "@sha256:" not in image:
        raise ValueError("Certification is not for this exact published runtime identity")
    from backend.modules.modeling.publication_probe_evidence import (
        full_context_evidence,
        provider_protocol_evidence,
        security_evidence,
    )
    from backend.modules.modeling.publication_quality import (
        accepted_precision_shortfall,
        verify_native_quality,
    )

    # A report's own pass flag is never the authority. Recompute from admitted native bytes.
    failures = []
    summaries = {}
    precision_shortfall_accepted = False
    if spec.role == "entity_extractor" and not evidence.accept_m1_quality:
        failures.append("m1_operator_quality_approval_missing")
    if evidence.quality is None:
        failures.append("native_quality_or_parity_evidence_missing")
    else:
        quality = verify_native_quality(
            read,
            _document(read, evidence.quality),
            spec,
            identity=expected,
            checkpoint=checkpoint,
            accept_precision_shortfall=evidence.accept_automatic_precision_shortfall,
        )
        summaries["quality"] = quality
        if quality["passed"] is not True:
            reasons = quality.get("reasons") or ["native_quality_or_parity_failed"]
            precision_shortfall_accepted = (
                evidence.accept_automatic_precision_shortfall
                and spec.role == "resolution_scorer"
                and accepted_precision_shortfall(reasons)
            )
            if not precision_shortfall_accepted:
                failures.extend(reasons)
    for name, verifier in (
        ("security", security_evidence),
        ("full_context", full_context_evidence),
        ("provider_protocol", provider_protocol_evidence),
    ):
        if checkpoint:
            checkpoint("Checking " + name + " evidence", 0, None)
        gate_reference = getattr(evidence, name)
        if gate_reference is None:
            failures.append(name + "_evidence_missing")
            continue
        summary = verifier(
            read,
            _document(read, gate_reference),
            spec,
            expected,
            **({"checkpoint": checkpoint} if name != "security" else {}),
        )
        summaries[name] = summary
        if summary["passed"] is not True:
            failures.append(name + "_failed")
    return {
        "evidence": evidence.model_dump(mode="json"),
        "reference": reference.model_dump(mode="json"),
        "report_references": {
            name: getattr(evidence, name).model_dump(mode="json")
            for name in ("security", "full_context", "provider_protocol", "quality")
            if getattr(evidence, name) is not None
        },
        "calculated_gates": summaries,
        "precision_shortfall_accepted": precision_shortfall_accepted,
        "m1_quality_accepted": spec.role == "entity_extractor" and evidence.accept_m1_quality,
        "eligible": not failures,
        # Reference names can identify private source material. The complete
        # reasons remain in the protected calculated-gates report.
        "unavailable_reason": (
            ", ".join(reason.partition(":")[0] for reason in failures) + " certification failed"
            if failures
            else None
        ),
    }
