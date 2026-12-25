"""Content-addressed, restart-safe resolution checkpoints."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.base import utcnow
from backend.models.knowledge.entity_resolution_checkpoints import (
    EntityResolutionCheckpoint,
)
from backend.modules.object_storage.base import ObjectNotFoundError, ObjectStorageBackend
from backend.modules.ontology.identity_resolution.metrics import (
    record_checkpoint_access,
    record_checkpoint_write,
)
from backend.modules.ontology.identity_resolution.pair_verdicts import (
    SHA256_DIGEST_RE,
    PairVerdictStore,
)
from backend.modules.ontology.identity_resolution.runs.progress import SessionFactory

CHECKPOINT_CODEX_PACKET = "codex_packet_v1"
CHECKPOINT_CANDIDATE_PARTITION = "candidate_partition_v1"
CHECKPOINT_CANDIDATE_INPUT = "candidate_input_v1"
CHECKPOINT_MODEL_INPUT = "m2_vector_inputs_v1"
CHECKPOINT_MODEL_INPUT_USE = "m2_input_use_v1"
_ARTIFACT_SCHEMA = "lodge.entity_resolution.scorer_checkpoint.v1"


class ResolutionCheckpointError(RuntimeError):
    """A durable scorer checkpoint failed integrity or persistence checks."""


class ResolutionCheckpointStore:
    """Persist immutable scorer results outside the pass transaction."""

    def __init__(
        self,
        *,
        tenant_id: uuid.UUID | None,
        project_id: uuid.UUID,
        run_id: uuid.UUID,
        session_factory: SessionFactory,
        storage: ObjectStorageBackend,
        lease_token: uuid.UUID | None = None,
    ) -> None:
        self.tenant_id = tenant_id
        self.project_id = project_id
        self._run_id = run_id
        self._session_factory = session_factory
        self._storage = storage
        self._lease_token = lease_token
        #: Per-pair scorer verdicts every run of the project shares (``pair_verdicts``).
        self.pair_verdicts = PairVerdictStore(
            tenant_id=tenant_id,
            project_id=project_id,
            run_id=run_id,
            session_factory=session_factory,
        )

    def assert_lease(self) -> None:
        if self._lease_token is None:
            return
        from backend.modules.ontology.identity_resolution.runs.run_leases import (
            assert_resolution_run_lease,
        )

        with self._session_factory() as session:
            assert_resolution_run_lease(
                session,
                run_id=self._run_id,
                lease_token=self._lease_token,
            )

    @property
    def run_id(self) -> uuid.UUID:
        """The durable root run that owns these restart checkpoints."""

        return self._run_id

    def load(self, *, kind: str, input_digest: str) -> dict[str, Any] | None:
        return self.load_many(kind=kind, input_digests=[input_digest]).get(input_digest)

    def load_many(
        self,
        *,
        kind: str,
        input_digests: list[str],
    ) -> dict[str, dict[str, Any]]:
        """Load many manifests with one database query, then verify each object."""

        for input_digest in input_digests:
            self._validate_identity(kind, input_digest)
        if not input_digests:
            return {}
        self.assert_lease()
        with self._session_factory() as session:
            statement = (
                select(EntityResolutionCheckpoint)
                .where(col(EntityResolutionCheckpoint.project_id) == self.project_id)
                .where(col(EntityResolutionCheckpoint.checkpoint_kind) == kind)
                .where(col(EntityResolutionCheckpoint.input_digest).in_(set(input_digests)))
            )
            if self.tenant_id is None:
                statement = statement.where(col(EntityResolutionCheckpoint.tenant_id).is_(None))
            else:
                statement = statement.where(
                    col(EntityResolutionCheckpoint.tenant_id) == self.tenant_id
                )
            manifests = {row.input_digest: row for row in session.exec(statement).all()}
        restored: dict[str, dict[str, Any]] = {}
        for input_digest in input_digests:
            manifest = manifests.get(input_digest)
            if manifest is None:
                record_checkpoint_access(kind=kind, hit=False)
                continue
            try:
                restored[input_digest] = self._load_artifact(
                    kind=kind,
                    input_digest=input_digest,
                    manifest=manifest,
                )
            except ObjectNotFoundError:
                self._delete_stale_manifest(manifest)
                record_checkpoint_access(kind=kind, hit=False)
                continue
            record_checkpoint_access(kind=kind, hit=True)
        return restored

    def _load_artifact(
        self,
        *,
        kind: str,
        input_digest: str,
        manifest: EntityResolutionCheckpoint,
    ) -> dict[str, Any]:
        try:
            with tenant_scope(self.tenant_id):
                compressed = self._storage.get(manifest.artifact_key)
            return self._decode_artifact(
                compressed,
                kind=kind,
                input_digest=input_digest,
                expected_sha256=manifest.artifact_sha256,
                expected_row_count=manifest.row_count,
            )
        except (ObjectNotFoundError, ResolutionCheckpointError):
            raise
        except Exception as exc:
            raise ResolutionCheckpointError(
                f"could not read {kind} checkpoint {input_digest}"
            ) from exc

    @staticmethod
    def _decode_artifact(
        compressed: bytes,
        *,
        kind: str,
        input_digest: str,
        expected_sha256: str | None,
        expected_row_count: int,
    ) -> dict[str, Any]:
        if (
            expected_sha256 is not None
            and hashlib.sha256(compressed).hexdigest() != expected_sha256
        ):
            raise ResolutionCheckpointError("artifact checksum does not match manifest")
        try:
            envelope = json.loads(gzip.decompress(compressed))
        except Exception as exc:
            raise ResolutionCheckpointError("checkpoint artifact is unreadable") from exc
        if (
            envelope.get("schema") != _ARTIFACT_SCHEMA
            or envelope.get("kind") != kind
            or envelope.get("input_digest") != input_digest
            or not isinstance(envelope.get("payload"), dict)
        ):
            raise ResolutionCheckpointError("checkpoint artifact identity is invalid")
        payload = envelope["payload"]
        results = payload.get("results")
        if kind == CHECKPOINT_CANDIDATE_PARTITION:
            if (
                not isinstance(results, str)
                or int(payload.get("fresh_pair_count", -1)) != expected_row_count
            ):
                raise ResolutionCheckpointError("candidate partition payload is invalid")
        elif not isinstance(results, (list, dict)) or len(results) != expected_row_count:
            raise ResolutionCheckpointError("checkpoint row count does not match manifest")
        return payload

    def _delete_stale_manifest(self, manifest: EntityResolutionCheckpoint) -> None:
        """Remove a manifest only when it still identifies the missing object."""

        with self._session_factory() as session:
            current = session.get(EntityResolutionCheckpoint, manifest.id)
            if (
                current is None
                or current.artifact_key != manifest.artifact_key
                or current.artifact_sha256 != manifest.artifact_sha256
            ):
                return
            session.delete(current)
            session.commit()

    def save(
        self,
        *,
        kind: str,
        input_digest: str,
        payload: dict[str, Any],
        row_count: int,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self._validate_identity(kind, input_digest)
        self.assert_lease()
        if row_count < 0:
            raise ValueError("row_count must be non-negative")
        envelope = {
            "schema": _ARTIFACT_SCHEMA,
            "kind": kind,
            "input_digest": input_digest,
            "payload": payload,
        }
        raw = json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode()
        compressed_buffer = io.BytesIO()
        with gzip.GzipFile(fileobj=compressed_buffer, mode="wb", mtime=0) as handle:
            handle.write(raw)
        compressed = compressed_buffer.getvalue()
        artifact_key = (
            "internal/entity-resolution/checkpoints/"
            f"{self.project_id}/{kind}/{input_digest}.json.gz"
        )
        try:
            with self._session_factory() as session:
                if kind in {CHECKPOINT_MODEL_INPUT, CHECKPOINT_MODEL_INPUT_USE}:
                    from backend.modules.ontology.identity_resolution.entity_encoder_models import (
                        require_entity_encoder_custody,
                    )

                    require_entity_encoder_custody(session)
                session.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
                    {
                        "lock_key": (
                            "resolution-checkpoint:"
                            f"{self.tenant_id}:{self.project_id}:{kind}:{input_digest}"
                        )
                    },
                )
                manifest = self._manifest(
                    session,
                    kind=kind,
                    input_digest=input_digest,
                )
                if manifest is not None:
                    if manifest.row_count != row_count:
                        raise ResolutionCheckpointError(
                            "checkpoint row count does not match the current input"
                        )
                    try:
                        self._load_artifact(
                            kind=kind,
                            input_digest=input_digest,
                            manifest=manifest,
                        )
                    except ObjectNotFoundError:
                        session.delete(manifest)
                        session.flush()
                    else:
                        session.commit()
                        return

                try:
                    with tenant_scope(self.tenant_id):
                        chosen = self._storage.get(artifact_key)
                except ObjectNotFoundError:
                    chosen = compressed
                    with tenant_scope(self.tenant_id):
                        self._storage.put(
                            artifact_key,
                            chosen,
                            content_type="application/gzip",
                        )
                self._decode_artifact(
                    chosen,
                    kind=kind,
                    input_digest=input_digest,
                    expected_sha256=None,
                    expected_row_count=row_count,
                )
                artifact_sha256 = hashlib.sha256(chosen).hexdigest()
                now = utcnow()
                session.add(
                    EntityResolutionCheckpoint(
                        id=uuid.uuid4(),
                        tenant_id=self.tenant_id,
                        project_id=self.project_id,
                        producer_run_id=self._run_id,
                        checkpoint_kind=kind,
                        input_digest=input_digest,
                        artifact_key=artifact_key,
                        artifact_sha256=artifact_sha256,
                        row_count=row_count,
                        metadata_json=dict(metadata or {}),
                        completed_at=now,
                        created_at=now,
                        updated_at=now,
                    )
                )
                session.commit()
            record_checkpoint_write(kind=kind, size=len(chosen))
        except (ResolutionCheckpointError, HTTPException):
            raise
        except Exception as exc:
            raise ResolutionCheckpointError(
                f"could not persist {kind} checkpoint {input_digest}"
            ) from exc

    def _manifest(
        self,
        session: Any,
        *,
        kind: str,
        input_digest: str,
    ) -> EntityResolutionCheckpoint | None:
        statement = (
            select(EntityResolutionCheckpoint)
            .where(col(EntityResolutionCheckpoint.project_id) == self.project_id)
            .where(col(EntityResolutionCheckpoint.checkpoint_kind) == kind)
            .where(col(EntityResolutionCheckpoint.input_digest) == input_digest)
        )
        if self.tenant_id is None:
            statement = statement.where(col(EntityResolutionCheckpoint.tenant_id).is_(None))
        else:
            statement = statement.where(col(EntityResolutionCheckpoint.tenant_id) == self.tenant_id)
        return session.exec(statement).one_or_none()

    @staticmethod
    def _validate_identity(kind: str, input_digest: str) -> None:
        if kind not in {
            CHECKPOINT_CODEX_PACKET,
            CHECKPOINT_CANDIDATE_PARTITION,
            CHECKPOINT_CANDIDATE_INPUT,
            CHECKPOINT_MODEL_INPUT,
            CHECKPOINT_MODEL_INPUT_USE,
        }:
            raise ValueError(f"unsupported resolution checkpoint kind: {kind!r}")
        if not SHA256_DIGEST_RE.fullmatch(input_digest):
            raise ValueError("input_digest must be a lowercase SHA-256 digest")


__all__ = [
    "CHECKPOINT_CANDIDATE_INPUT",
    "CHECKPOINT_MODEL_INPUT",
    "CHECKPOINT_MODEL_INPUT_USE",
    "CHECKPOINT_CANDIDATE_PARTITION",
    "CHECKPOINT_CODEX_PACKET",
    "ResolutionCheckpointError",
    "ResolutionCheckpointStore",
]
