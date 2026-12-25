"""Prepare the governed input an operation function receives."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.function_graph_snapshot import (
    graph_snapshot_input,
    operation_target_input,
)


@dataclass(frozen=True)
class FunctionInputs:
    values: list[dict[str, Any]]
    graph: dict[str, Any] | None = None
    encoded: bytes | None = None
    sha256: str | None = None


def prepare_function_inputs(
    session: Session,
    *,
    run: OntologyOperationRun,
    target: Entity,
    config: dict[str, Any],
    as_of: datetime | None = None,
    lock_target: bool = False,
    check_cancel: Callable[[], None] | None = None,
) -> FunctionInputs:
    if check_cancel is not None:
        check_cancel()
    if config.get("graph_snapshot") is None:
        if lock_target:
            session.refresh(target, with_for_update=True)
        return FunctionInputs(values=[operation_target_input(session, run=run, target=target)])
    graph, encoded, sha256 = graph_snapshot_input(
        session,
        run=run,
        target=target,
        config=config["graph_snapshot"],
        as_of=as_of,
        check_cancel=check_cancel,
    )
    root = next(entity for entity in graph["entities"] if entity["id"] == str(target.id))
    return FunctionInputs(
        values=[
            {
                "kind": "operation_target",
                "entity_id": root["id"],
                "entity_type": root["entity_type"],
                "canonical_name": root["canonical_name"],
                "properties": root["properties"],
            },
            {"kind": "operation_graph_snapshot", **graph},
        ],
        graph=graph,
        encoded=encoded,
        sha256=sha256,
    )
