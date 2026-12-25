"""Storage for the exact graph a function-backed operation run evaluated.

The run result keeps a compact index (ids and the traversal contract) and the
snapshot's SHA-256. The snapshot itself is stored, one row per run, in
``ontology_operation_input_snapshots`` as the canonical bytes that digest was
computed over, so the 256,000-byte run result bound measures the decision, not
the evidence it was made from.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import insert
from sqlmodel import Session, select

from backend.models.knowledge.ontology_operation_input_snapshots import (
    OntologyOperationInputSnapshot,
)
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.errors import OperationValidationError

#: The stored snapshot's own bound. The traversal caps (1,000 entities, 4,000
#: relationships) bound its row count but not its property payload; 16 MiB
#: leaves an average of about 3.3 KB per row at those caps, well beyond an
#: ordinary governed property set, while keeping one decision input from
#: becoming an unbounded value. A larger input fails the run; it is never
#: truncated.
MAX_INPUT_SNAPSHOT_BYTES = 16 * 1024 * 1024

#: Keys of ``run.result`` that describe the run's stored input snapshot.
SNAPSHOT_SHA_KEY = "graph_snapshot_sha256"
SNAPSHOT_INDEX_KEY = "graph_snapshot_index"


class InputSnapshotIntegrityError(RuntimeError):
    """A run's stored input snapshot is missing or no longer matches its digest."""


def encode_snapshot(snapshot: dict[str, Any]) -> tuple[bytes, str]:
    """The canonical bytes of ``snapshot`` and their SHA-256, within the store's bound."""

    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
    if len(encoded) > MAX_INPUT_SNAPSHOT_BYTES:
        raise OperationValidationError(
            f"function graph snapshot is {len(encoded)} bytes, above the "
            f"{MAX_INPUT_SNAPSHOT_BYTES}-byte input snapshot bound; narrow the configured "
            "traversal or property projection"
        )
    return encoded, hashlib.sha256(encoded).hexdigest()


def snapshot_index(snapshot: dict[str, Any]) -> dict[str, Any]:
    """What a run keeps in place of the snapshot: identity, topology ids, contract."""

    return {
        "schema_version": snapshot["schema_version"],
        "root_entity_id": snapshot["root_entity_id"],
        "entity_ids": [row["id"] for row in snapshot["entities"]],
        "relationship_ids": [row["id"] for row in snapshot["relationships"]],
        "traversal": snapshot["traversal"],
        "timeseries_sources": snapshot.get("timeseries_sources", []),
    }


def store_input_snapshot(
    session: Session,
    *,
    run: OntologyOperationRun,
    encoded: bytes,
    sha256: str,
) -> None:
    """Persist the run's canonical snapshot bytes in the run's own scope."""

    session.execute(
        insert(OntologyOperationInputSnapshot).values(
            id=uuid.uuid4(),
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            project_branch_id=run.project_branch_id,
            operation_run_id=run.id,
            sha256=sha256,
            snapshot=encoded.decode(),
        )
    )


def verify_input_snapshot_row(
    row: OntologyOperationInputSnapshot | None,
    run: OntologyOperationRun,
) -> dict[str, Any]:
    """Verify an already-loaded snapshot row against its run's recorded digest.

    Split out of :func:`load_verified_input_snapshot` so a caller that has
    already fetched the row (e.g. a backfill paging through
    ``ontology_operation_input_snapshots`` itself) verifies it directly
    instead of paying a second lookup query for the same row.
    """

    result = run.result if isinstance(run.result, dict) else {}
    if (
        row is None
        or row.project_id != run.project_id
        or row.tenant_id != run.tenant_id
        or row.sha256 != result.get(SNAPSHOT_SHA_KEY)
    ):
        raise InputSnapshotIntegrityError("operation run input snapshot is unavailable")
    if hashlib.sha256(row.snapshot.encode()).hexdigest() != row.sha256:
        raise InputSnapshotIntegrityError(
            "stored operation input snapshot does not match its recorded SHA-256"
        )
    return json.loads(row.snapshot)  # type: ignore[no-any-return]


def load_verified_input_snapshot(
    session: Session,
    run: OntologyOperationRun,
) -> tuple[OntologyOperationInputSnapshot, dict[str, Any]]:
    """The run's stored snapshot row and parsed content, verified against the run's digest."""

    row = session.exec(
        select(OntologyOperationInputSnapshot).where(
            OntologyOperationInputSnapshot.operation_run_id == run.id
        )
    ).first()
    parsed = verify_input_snapshot_row(row, run)
    assert row is not None  # narrowed by verify_input_snapshot_row raising otherwise
    return row, parsed


__all__ = [
    "MAX_INPUT_SNAPSHOT_BYTES",
    "SNAPSHOT_INDEX_KEY",
    "SNAPSHOT_SHA_KEY",
    "InputSnapshotIntegrityError",
    "encode_snapshot",
    "load_verified_input_snapshot",
    "snapshot_index",
    "store_input_snapshot",
    "verify_input_snapshot_row",
]
