"""Revision-fenced, worker-verified completeness of normalized summary inputs."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Sequence

import redis
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql
from backend.migrations.read_version_triggers import trigger_names
from backend.migrations.summary_input_versions import SUMMARY_INPUT_TABLES
from backend.migrations.summary_integrity_versions import SUMMARY_INTEGRITY_TABLES
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.read_cache.fence import FenceExtension, read_fence
from backend.modules.ontology.timeseries.summary_cache_storage import cache_client
from backend.modules.ontology.timeseries.summary_projection_wait import (
    unavailable_error,
    warming_error,
)
from backend.modules.permissions.data_access.record_admission import (
    assert_governed,
    operation_denials,
)

_TTL_SECONDS = 600
_LEASE_SECONDS = 300
logger = logging.getLogger(__name__)

_PROOF_TRIGGER_TABLES = sorted(
    {spec.table for spec in (*SUMMARY_INPUT_TABLES, *SUMMARY_INTEGRITY_TABLES)}
)
_PROOF_TRIGGER_NAMES = trigger_names()
_PROOF_TRIGGER_FENCE = FenceExtension(
    name="summary_integrity_triggers",
    columns="""(SELECT count(*) FROM pg_trigger
        WHERE tgrelid::regclass::text = ANY(:proof_trigger_tables)
          AND tgname = ANY(:proof_trigger_names)
          AND tgenabled IN ('O', 'A')) AS summary_integrity_trigger_count""",
    parameters={
        "proof_trigger_tables": _PROOF_TRIGGER_TABLES,
        "proof_trigger_names": _PROOF_TRIGGER_NAMES,
    },
    fence=lambda row: (
        "installed"
        if row.summary_integrity_trigger_count
        == len(_PROOF_TRIGGER_TABLES) * len(_PROOF_TRIGGER_NAMES)
        else None
    ),
)


@dataclass(frozen=True)
class IntegrityProof:
    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    branch_id: uuid.UUID | None
    property_names: frozenset[str]
    mapping_ids: frozenset[uuid.UUID]
    version: str

    @property
    def key(self) -> str:
        digest = hashlib.sha256(
            json.dumps(
                [
                    str(self.project_id),
                    str(self.tenant_id),
                    str(self.branch_id),
                    sorted(self.property_names),
                    sorted(map(str, self.mapping_ids)),
                    self.version,
                ],
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        return f"ontology:summary-integrity:v1:{digest}"

    @property
    def lease_key(self) -> str:
        return (
            f"ontology:summary-integrity:lease:{self.tenant_id}:{self.project_id}:{self.branch_id}"
        )


def integrity_version(session: Session, project_id: uuid.UUID) -> str | None:
    """Name the input revision only when every version trigger is active."""
    fence = read_fence(
        session, project_id=project_id, entity_type=None, relationships=True,
        extensions=(_PROOF_TRIGGER_FENCE,),
    )
    if not fence.triggers_installed or fence.own_writes or fence.extension_fence is None:
        return None
    return fence.data_version


_VISIBLE_MAPPINGS = text(f"""
    SELECT mapping.id, datatable.id FROM tabular_ontology_mappings mapping
    JOIN data_tables datatable ON datatable.id = mapping.datatable_id
    WHERE mapping.project_id = :project_id
      AND mapping.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
      AND mapping.status = 'active' AND datatable.archived_at IS NULL
      AND ({main_owned_sql("mapping", table="tabular_ontology_mappings")}
           OR {branch_owned_sql("mapping", param="branch_id", table="tabular_ontology_mappings")})
      AND EXISTS (
        SELECT 1 FROM jsonb_array_elements(
          COALESCE(mapping.mapping_config -> 'time_series_properties', '[]'::jsonb)
        ) configured WHERE configured ->> 'property' = ANY(CAST(:property_names AS text[]))
      )
""")
_VISIBLE_DIRECT = text(f"""
    SELECT EXISTS (SELECT 1 FROM entity_timeseries_observations observation
      WHERE observation.project_id = :project_id
        AND observation.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
        AND observation.property_name = ANY(CAST(:property_names AS text[]))
        AND ({main_owned_sql("observation", table="entity_timeseries_observations")}
             OR {
    branch_owned_sql("observation", param="branch_id", table="entity_timeseries_observations")
}))
""")


def current_integrity_proof(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    branch_id: uuid.UUID | None,
    property_names: Sequence[str],
) -> IntegrityProof | None:
    """Fence the visible mappings, including legacy mappings without definitions."""
    params = {
        "project_id": project_id,
        "tenant_id": tenant_id,
        "branch_id": branch_id,
        "property_names": list(property_names),
    }
    assert_governed(session)
    if session.execute(_VISIBLE_DIRECT, params).scalar_one():
        raise ValueError(
            "Cohort summaries require complete normalized time-series coverage; "
            "publish or rebuild the affected mapping first."
        )
    mappings = session.execute(_VISIBLE_MAPPINGS, params).all()
    table_denials = operation_denials(
        session, project_id, AssetKind.DATATABLE, [row[1] for row in mappings], "aggregate"
    )
    mapping_denials = operation_denials(
        session,
        project_id,
        AssetKind.TABULAR_ONTOLOGY_MAPPING,
        [row[0] for row in mappings],
        "aggregate",
    )
    mapping_ids = frozenset(
        mapping_id
        for mapping_id, table_id in mappings
        if "" not in table_denials.get(table_id, ())
        and "" not in mapping_denials.get(mapping_id, ())
    )
    version = integrity_version(session, project_id)
    if version is None:
        return None
    return IntegrityProof(
        project_id, tenant_id, branch_id, frozenset(property_names), mapping_ids, version
    )


def require_integrity(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    branch_id: uuid.UUID | None,
    property_names: Sequence[str],
) -> IntegrityProof:
    """Use only a complete current proof; request a bounded worker check otherwise."""
    proof = current_integrity_proof(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        branch_id=branch_id,
        property_names=property_names,
    )
    if proof is None:
        raise unavailable_error()
    try:
        client = cache_client()
        status = client.get(proof.key)
        if status in (b"complete", "complete"):
            return proof
        if status in (b"incomplete", "incomplete"):
            raise ValueError(
                "Cohort summaries require complete normalized time-series coverage; "
                "publish or rebuild the affected mapping first."
            )
        token = uuid.uuid4().hex
        if client.set(proof.lease_key, token, nx=True, ex=_LEASE_SECONDS):
            from backend.workers.summary_integrity import verify_summary_integrity

            try:
                verify_summary_integrity.send(
                    str(project_id),
                    str(tenant_id) if tenant_id else None,
                    str(branch_id) if branch_id else None,
                    sorted(proof.property_names),
                    sorted(map(str, proof.mapping_ids)),
                    proof.version,
                    token,
                )
            except Exception as exc:
                try:
                    release_lease(client, proof.lease_key, token)
                except redis.RedisError:
                    logger.warning("Could not release summary integrity lease", exc_info=True)
                logger.warning("Could not queue summary integrity verification", exc_info=True)
                raise unavailable_error() from exc
    except redis.RedisError as exc:
        raise unavailable_error() from exc
    raise warming_error()


def is_current(session: Session, proof: IntegrityProof) -> bool:
    return (
        current_integrity_proof(
            session,
            project_id=proof.project_id,
            tenant_id=proof.tenant_id,
            branch_id=proof.branch_id,
            property_names=sorted(proof.property_names),
        )
        == proof
    )


def assert_valid(
    session: Session,
    proof: IntegrityProof,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    branch_id: uuid.UUID | None,
    property_names: Sequence[str],
) -> None:
    if (
        proof.project_id != project_id
        or proof.tenant_id != tenant_id
        or proof.branch_id != branch_id
        or proof.property_names != frozenset(property_names)
        or not is_current(session, proof)
    ):
        raise warming_error()
    try:
        if cache_client().get(proof.key) not in (b"complete", "complete"):
            raise warming_error()
    except redis.RedisError as exc:
        raise unavailable_error() from exc


def release_lease(client: redis.Redis, key: str, token: str) -> None:
    client.eval(
        "if redis.call('get', KEYS[1]) == ARGV[1] "
        "then return redis.call('del', KEYS[1]) else return 0 end",
        1,
        key,
        token,
    )
