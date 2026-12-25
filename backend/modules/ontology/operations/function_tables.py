"""Publish opted-in action function tables with the action's input access."""

from __future__ import annotations

import math
import uuid
from typing import Any

import pandas as pd
from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.api_key_origin import current_api_key_origin
from backend.core.auth.base import AuthUser
from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.policies.project_policy import ProjectPolicyOperation, enforce_project_policy
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.assets.edges import EMITTER_KIND_SYSTEM, EmitterEnvelope
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.api_keys.merge_grant import keys_without_scope
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.modules.managed_pipelines.function_manifest import _inline_output_columns
from backend.modules.ontology.operations.authority import (
    run_authorizing_capabilities,
    writing_actor_id,
)
from backend.modules.ontology.operations.errors import OperationValidationError


def split_table_outputs(config: dict, manifest: dict) -> tuple[dict, list[tuple[int, dict]]]:
    if config.get("save_tables") is not True:
        return manifest, []
    outputs = list(manifest["outputs"])
    tables = []
    for index, output in enumerate(outputs):
        if output.get("asset_kind") != "datatable":
            continue
        if output.get("asset_id") is not None:
            if "rows" in output:
                raise OperationValidationError(
                    f"outputs[{index}] cannot write rows to an existing table"
                )
            continue
        rows = output.get("rows")
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise OperationValidationError(f"outputs[{index}].rows must be objects")
        tables.append((index, output))
        outputs[index] = None
    return {**manifest, "outputs": outputs}, tables


def _require_writer(session: Session, run: OntologyOperationRun) -> uuid.UUID:
    actor_id = writing_actor_id(run)
    actor = session.get(User, actor_id, populate_existing=True) if actor_id else None
    if (
        actor is None
        or not actor.is_active
        or "asset.write.content" not in run_authorizing_capabilities(session, run)
    ):
        raise OperationValidationError("The action authorizer cannot create tables")
    origins = set(run.origin_api_key_ids or ()) | set(current_api_key_origin())
    if keys_without_scope(
        session, origins, "write:documents", project_id=run.project_id, tenant_id=run.tenant_id
    ):
        raise OperationValidationError("An API key cannot create the action's tables")
    user = AuthUser(
        user_id=str(actor.id),
        email=actor.email,
        display_name=actor.display_name,
        tenant_id=actor.tenant_id,
        is_admin=actor.is_admin,
    )
    enforce_project_policy(
        session,
        project_id=run.project_id,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        actor=user,
    )
    return actor.id


def materialize_action_tables(
    session: Session, run: OntologyOperationRun, outputs: list[tuple[int, dict]], function_id: str
) -> list[tuple[int, dict[str, Any]]]:
    actor = _require_writer(session, run)
    produced = []
    for index, output in outputs:
        rows = output["rows"]
        columns = _inline_output_columns(output.get("columns"), rows, index=index)
        selected = set(columns) if columns is not None else None
        if selected is not None and any(set(row) - selected for row in rows):
            raise OperationValidationError(f"outputs[{index}].columns omits returned fields")
        display_name = output.get("display_name") or "Action results"
        if not isinstance(display_name, str) or not display_name.strip() or len(display_name) > 256:
            raise OperationValidationError(f"outputs[{index}].display_name is invalid")

        def protect(writer: Session, table) -> None:
            record_edge(
                writer,
                upstream_kind=AssetKind.ONTOLOGY_OPERATION,
                upstream_id=run.id,
                downstream_kind=AssetKind.DATATABLE,
                downstream_id=table.id,
                edge_type="produces",
                tenant_id=run.tenant_id,
                edge_metadata={"function_id": function_id, "output_index": index},
                emitter=EmitterEnvelope(
                    emitter_kind=EMITTER_KIND_SYSTEM, user_id=actor, run_id=run.id
                ),
            )
            claim = writer.scalar(
                text("SELECT lodge_action_table_context(:run,:table)"),
                {"run": run.id, "table": table.id},
            )
            payload, signature = sign_auth_assertion("lodge-db:action-table", claim)
            writer.execute(
                text("SELECT lodge_protect_action_table(:payload,:signature)"),
                {"payload": payload, "signature": signature},
            )

        table = create_table_from_dataframe(
            session,
            run.project_id,
            display_name.strip(),
            _table_frame(rows, columns, index=index),
            source_filename=f"action-{run.id}.json",
            producer_kind="operation_function",
            producer_ref=str(run.id),
            transactional=True,
            before_snapshot=protect,
            transaction_message="action function output",
            materialization_context={
                "producer_kind": "ontology_operation",
                "producer_id": str(run.id),
                "function_id": function_id,
                "project_id": str(run.project_id),
            },
        )
        produced.append(
            (
                index,
                {
                    "asset_kind": "datatable",
                    "asset_id": str(table.id),
                    "display_name": table.display_name,
                    "row_count": table.row_count,
                    "role": str(output.get("role") or "function_output"),
                },
            )
        )
    _require_writer(session, run)  # A key can be revoked while a table is written.
    return produced


def _table_frame(rows: list[dict], columns: list[str] | None, *, index: int) -> pd.DataFrame:
    """Preserve JSON scalars exactly; refuse values the table engine would coerce."""
    names = columns if columns is not None else list(dict.fromkeys(k for row in rows for k in row))
    if not all(isinstance(name, str) for name in names):
        raise OperationValidationError(f"outputs[{index}] contains an invalid column name")
    if len({name.lower() for name in names}) != len(names):
        raise OperationValidationError(f"outputs[{index}] contains duplicate columns")
    series = {}
    for name in names:
        if is_internal_column(name.lower()) or name.lower().startswith("__lodge_"):
            raise OperationValidationError(f"outputs[{index}] contains a reserved column")
        values = [row.get(name) for row in rows]
        kinds = {type(value) for value in values if value is not None}
        if kinds <= {int}:
            if any(value is not None and not -(2**63) <= value < 2**63 for value in values):
                raise OperationValidationError(f"outputs[{index}].{name} exceeds integer range")
            dtype = "Int64" if kinds else "string"
        elif kinds <= {int, float}:
            if any(
                value is not None
                and (
                    (type(value) is int and abs(value) > 2**53)
                    or (type(value) is float and not math.isfinite(value))
                )
                for value in values
            ):
                raise OperationValidationError(f"outputs[{index}].{name} cannot be stored exactly")
            dtype = "Float64"
        elif kinds == {str}:
            dtype = "string"
        elif kinds == {bool}:
            dtype = "boolean"
        else:
            raise OperationValidationError(f"outputs[{index}].{name} must contain one scalar type")
        series[name] = pd.Series(pd.array(values, dtype=dtype))
    return pd.DataFrame(series, index=range(len(rows)))
