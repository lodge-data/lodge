"""Complete, governed world-state inputs for external task adapters."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from typing import Any

from sqlmodel import Session

from backend.core.policies.project_policy import (
    ProjectPolicyError,
    ProjectPolicyOperation,
    enforce_project_policy,
)
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.site_models import SpatialWorldSnapshot
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_protocol import ExternalTaskClient
from backend.modules.ontology.operations.protected_values import withheld_record_ids
from backend.modules.ontology.spatial.snapshot_integrity import (
    serialize_spatial_world_snapshot,
    verify_spatial_world_snapshot,
)
from backend.modules.permissions.data_access.record_admission import hidden_ids

WORLD_SNAPSHOT_INPUT_NAME = "world_snapshot.json"
WORLD_SNAPSHOT_CONTENT_TYPE = "application/vnd.lodge.spatial-world-snapshot+json"
WORLD_ASSETS_INPUT_NAME = "world_assets.tar"
WORLD_ASSETS_CONTENT_TYPE = "application/vnd.lodge.spatial-world-assets+tar"
WORLD_ASSETS_MANIFEST_SCHEMA = "lodge.spatial-world-assets.v1"
RESERVED_WORLD_INPUT_NAMES = frozenset({WORLD_SNAPSHOT_INPUT_NAME, WORLD_ASSETS_INPUT_NAME})


def world_snapshot_entity_ids(snapshot: SpatialWorldSnapshot) -> set[uuid.UUID]:
    """Return the complete identity scope frozen into an attested world snapshot."""

    entities = snapshot.snapshot.get("entities")
    if not isinstance(entities, list) or not entities:
        raise OperationValidationError("external task input snapshot has no entities")
    identifiers: set[uuid.UUID] = set()
    for entity in entities:
        if not isinstance(entity, dict) or "id" not in entity:
            raise OperationValidationError("external task input snapshot has invalid entities")
        try:
            identifier = uuid.UUID(str(entity["id"]))
        except (TypeError, ValueError) as exc:
            raise OperationValidationError(
                "external task input snapshot has invalid entities"
            ) from exc
        if identifier in identifiers:
            raise OperationValidationError(
                "external task input snapshot has duplicate entity identities"
            )
        identifiers.add(identifier)
    if len(identifiers) != snapshot.entity_count:
        raise OperationValidationError(
            "external task input snapshot entity count does not match its declaration"
        )
    return identifiers


def enforce_world_snapshot_policy(
    session: Session,
    *,
    run: OntologyOperationRun,
    snapshot: SpatialWorldSnapshot,
) -> None:
    """Authorize disclosure of one complete, immutable world snapshot.

    The snapshot freezes copies of records and their values. A human-authorized
    run may disclose it only when its principal can currently read every record
    it covers, with every protected value: a partial or redacted world would
    misrepresent what the task ran against, so any gap refuses the whole input.
    """

    actor_id = run.approved_by or run.executed_by or run.proposed_by
    enforce_world_asset_read(
        session,
        run=run,
        actor_id=actor_id,
        asset_kind="spatial_world_snapshot",
        asset_id=snapshot.id,
        details={"snapshot_hash": snapshot.content_hash},
    )
    for collection_name, kind in (
        ("entities", AssetKind.ENTITY),
        ("relationships", AssetKind.RELATIONSHIP),
    ):
        collection = snapshot.snapshot.get(collection_name)
        if not isinstance(collection, list):
            raise OperationValidationError("external task input snapshot is malformed")
        ids: list[uuid.UUID] = []
        for item in collection:
            if not isinstance(item, dict):
                raise OperationValidationError("external task input snapshot is malformed")
            try:
                ids.append(uuid.UUID(str(item.get("id"))))
            except (TypeError, ValueError) as exc:
                raise OperationValidationError("external task input snapshot is malformed") from exc
        if hidden_ids(session, run.project_id, kind, ids) or withheld_record_ids(
            session, kind, ids
        ):
            raise OperationValidationError(
                "external task world snapshot contains restricted ontology data"
            )


def upload_world_snapshot(
    client: ExternalTaskClient,
    *,
    task_id: str,
    snapshot: SpatialWorldSnapshot,
    max_input_bytes: int,
    other_input_bytes: int = 0,
    cancel_check: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Stage the exact canonical snapshot bytes every external task must consume."""

    if not verify_spatial_world_snapshot(snapshot):
        raise OperationValidationError("external task input snapshot failed verification")
    content = serialize_spatial_world_snapshot(snapshot.snapshot)
    if other_input_bytes + len(content) > max_input_bytes:
        raise OperationValidationError(
            f"external_task inputs exceed the endpoint limit of {max_input_bytes} bytes"
        )
    payload = {
        "name": WORLD_SNAPSHOT_INPUT_NAME,
        "path": f"inputs/{WORLD_SNAPSHOT_INPUT_NAME}",
        "source_kind": "spatial_world_snapshot",
        "source_id": str(snapshot.id),
        "filename": WORLD_SNAPSHOT_INPUT_NAME,
        "content_type": WORLD_SNAPSHOT_CONTENT_TYPE,
        "size_bytes": len(content),
        "sha256": snapshot.content_hash,
    }
    check_cancelled = cancel_check or (lambda: None)
    check_cancelled()
    client.upload_input(
        task_id=task_id,
        artifact=payload,
        source=_read_bytes(content, cancel_check=check_cancelled),
    )
    return payload


def enforce_world_asset_read(
    session: Session,
    *,
    run: OntologyOperationRun,
    actor_id: uuid.UUID | None,
    asset_kind: str,
    asset_id: uuid.UUID,
    details: dict[str, Any],
) -> None:
    try:
        enforce_project_policy(
            session,
            project_id=run.project_id,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            actor_id=actor_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            disclosure_asset_type=asset_kind,
            disclosure_details={
                "purpose": "external_task_input",
                "operation_run_id": str(run.id),
                **details,
            },
        )
    except ProjectPolicyError as exc:
        raise OperationValidationError("project policy blocked external task world data") from exc


def _read_bytes(
    content: bytes, *, cancel_check: Callable[[], None], chunk_bytes: int = 1024 * 1024
) -> Iterator[bytes]:
    for offset in range(0, len(content), chunk_bytes):
        cancel_check()
        yield content[offset : offset + chunk_bytes]


__all__ = [
    "RESERVED_WORLD_INPUT_NAMES",
    "WORLD_ASSETS_CONTENT_TYPE",
    "WORLD_ASSETS_INPUT_NAME",
    "WORLD_ASSETS_MANIFEST_SCHEMA",
    "WORLD_SNAPSHOT_CONTENT_TYPE",
    "WORLD_SNAPSHOT_INPUT_NAME",
    "enforce_world_asset_read",
    "enforce_world_snapshot_policy",
    "world_snapshot_entity_ids",
    "upload_world_snapshot",
]
