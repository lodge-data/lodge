"""Scorer verdicts kept per pair content, so no run pays twice for the same question.

A verdict is a pure function of the scorer and the exact text it was shown, so
it is stored under ``pair_content_digest`` (model identity, both record ids, and
both rendered records) and reused by every later run of the project: a retry, a
resumed run, and the re-run a source refresh schedules. A record whose text
changed, a new record, or a new model produces a digest no row answers, and only
those pairs are scored again.

Rows live in Postgres, one per pair: a run asks for thousands of exact keys at
once, several workers write concurrently, and the rows are tiny. Inserts are
idempotent (``ON CONFLICT DO NOTHING``): two runs scoring the same content
agree on what it means, and the first row stands.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Iterable
from typing import Any, cast

from sqlalchemy.dialects.postgresql import insert
from sqlmodel import col, select

from backend.models.base import utcnow
from backend.models.knowledge.entity_resolution_checkpoints import EntityResolutionPairVerdict
from backend.modules.ontology.identity_resolution.outcomes import PairResolution
from backend.modules.ontology.identity_resolution.runs.progress import SessionFactory

SHA256_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
# Bounds one statement's parameter list; a large run reads and writes in several.
_CHUNK = 5000


def pair_content_digest(*, model_identity: str, key: str, pair: list[str]) -> str:
    """Identity of one scored pair: the model, the two record ids, and the text shown.

    Not ``key`` alone: a record edited between runs is a new question. Not text
    alone either: ``key`` holds the two record ids, which keeps a verdict from
    answering for another tenant's look-alike records. ``model_identity`` is the
    served model's metadata (``adjudication.py``), so a swapped checkpoint, a
    changed serving prompt, or a new render version misses and is rescored.
    """

    digest = hashlib.sha256()
    digest.update(b"lodge.identity_resolution.m3_pair.v1\0")
    digest.update(model_identity.encode())
    digest.update(b"\0")
    digest.update(key.encode())
    for field in pair:
        digest.update(b"\0")
        digest.update(field.encode())
    return digest.hexdigest()


class PairVerdictStore:
    """Load and record one project's scorer verdicts by pair content digest."""

    def __init__(
        self,
        *,
        tenant_id: uuid.UUID | None,
        project_id: uuid.UUID,
        run_id: uuid.UUID | None,
        session_factory: SessionFactory,
    ) -> None:
        self._tenant_id = tenant_id
        self._project_id = project_id
        self._run_id = run_id
        self._session_factory = session_factory

    def load(self, content_digests: Iterable[str]) -> dict[str, PairResolution]:
        digests = sorted(set(content_digests))
        _require_digests(digests)
        verdict = EntityResolutionPairVerdict
        found: dict[str, PairResolution] = {}
        with self._session_factory() as session:
            for start in range(0, len(digests), _CHUNK):
                statement = select(
                    verdict.content_digest, verdict.outcome, verdict.confidence
                ).where(
                    col(verdict.project_id) == self._project_id,
                    col(verdict.content_digest).in_(digests[start : start + _CHUNK]),
                    _tenant_predicate(self._tenant_id),
                )
                for digest, outcome, confidence in session.exec(statement).all():
                    # from_payload holds the outcome to the known set, so a row
                    # written by anything else degrades to review, never to a link.
                    found[digest] = PairResolution.from_payload(
                        {"outcome": outcome, "confidence": confidence}
                    )
        return found

    def save(self, verdicts: list[tuple[str, PairResolution]]) -> None:
        if not verdicts:
            return
        _require_digests([digest for digest, _resolution in verdicts])
        now = utcnow()
        rows = [
            {
                "tenant_id": self._tenant_id,
                "project_id": self._project_id,
                "content_digest": digest,
                "outcome": resolution.outcome,
                "confidence": float(resolution.confidence),
                "producer_run_id": self._run_id,
                "created_at": now,
            }
            for digest, resolution in verdicts
        ]
        table = cast(Any, EntityResolutionPairVerdict).__table__
        with self._session_factory() as session:
            for start in range(0, len(rows), _CHUNK):
                session.execute(
                    insert(table)
                    .values(rows[start : start + _CHUNK])
                    .on_conflict_do_nothing(index_elements=["project_id", "content_digest"])
                )
            session.commit()


def _tenant_predicate(tenant_id: uuid.UUID | None):
    column = col(EntityResolutionPairVerdict.tenant_id)
    return column.is_(None) if tenant_id is None else column == tenant_id


def _require_digests(digests: Iterable[str]) -> None:
    for digest in digests:
        if not SHA256_DIGEST_RE.fullmatch(digest):
            raise ValueError("pair verdict digests must be lowercase sha256 hex")


__all__ = ["SHA256_DIGEST_RE", "PairVerdictStore", "pair_content_digest"]
