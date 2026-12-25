"""Generalize QuickBooks writes into the provider-neutral connector_write path.

The QuickBooks object-action adapter, pipeline node, and writeback target
become ``connector_write``, with the provider named in the config. Every
stored row that names the old values is rewritten in the same step so no
definition, version snapshot, queued run, pending writeback, or receipt is
left on a shape the application no longer reads:

- operation types: ``execution_adapter`` and ``adapter_config`` (``entity`` ->
  ``record_type``, plus ``connector_type``); each rewritten type gets a new
  revision so its history keeps describing what it runs.
- operation runs: the config copied onto ``result`` at enqueue time.
- pipeline nodes, run nodes, and definition version snapshots: ``node_type``
  and node config; snapshot fingerprints are recomputed.
- writeback effects: ``target_kind`` and the payload/result record spec.
- provider receipts: the request spec, with its hash recomputed so a replay
  of an already-written key still returns the stored response.

Revision ID: 0668
Revises: 0667
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0668"
down_revision = "0667"
branch_labels = None
depends_on = None

# Frozen allow-lists (a migration must not read the live enums).
_NODE_TYPES = (
    "connector_sync",
    "datatable_materialization",
    "transform_run",
    "function_run",
    "ontology_query",
    "model_predict",
    "agent_run",
    "stream_analytics",
    "geocode",
    "web_enrich",
    "quality_check",
    "notification",
    "external_webhook",
    "property_writeback",
    "video_annotations",
)
_TARGETS = ("notification", "alert_channel", "webhook_subscription", "email")
_ADAPTERS = (
    "noop",
    "notification",
    "webhook",
    "email",
    "function",
    "agent_task",
    "model_inference",
    "media_comparison",
    "observation_identity_correction",
    "resource_task",
    "route_planning",
)

# 0631's definition shape and digest, spelled out so this keeps its meaning.
_DEFINITION_SQL = (
    "jsonb_build_object("
    "'name', t.name, "
    "'target_entity_type', t.target_entity_type, "
    "'allowed_source_states', t.allowed_source_states, "
    "'resulting_state', t.resulting_state, "
    "'approval_policy', t.approval_policy, "
    "'parameter_schema', t.parameter_schema, "
    "'effect_schema', t.effect_schema, "
    "'execution_adapter', t.execution_adapter, "
    "'adapter_config', t.adapter_config, "
    "'side_effect_kind', t.side_effect_kind, "
    "'status', t.status)"
)
_SHA256_SQL = "encode(sha256(convert_to(({definition})::text, 'UTF8')), 'hex')"


def _to_generic(config: dict[str, Any]) -> dict[str, Any]:
    result = {key: value for key, value in config.items() if key != "entity"}
    result["connector_type"] = "quickbooks"
    if "entity" in config:
        result["record_type"] = config["entity"]
    return result


def _to_quickbooks(config: dict[str, Any]) -> dict[str, Any]:
    result = {
        key: value for key, value in config.items() if key not in {"record_type", "connector_type"}
    }
    if "record_type" in config:
        result["entity"] = config["record_type"]
    return result


def _fingerprint(snapshot: dict[str, Any]) -> str:
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _receipt_hash(request: dict[str, Any]) -> str:
    canonical = json.dumps(request, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


# Every name interpolated into SQL text below is a constant of this migration;
# row values always travel as bound parameters.
def _rewrite_json_rows(
    bind, *, table: str, column: str, where: str, rewrite, extra_set: str = ""
) -> None:
    rows = bind.execute(sa.text(f"SELECT id, {column} FROM {table} WHERE {where}")).all()
    for row_id, value in rows:
        updated, extra = rewrite(value)
        params = {"id": row_id, "value": json.dumps(updated), **extra}
        bind.execute(
            sa.text(
                f"UPDATE {table} SET {column} = CAST(:value AS jsonb){extra_set} WHERE id = :id"
            ),
            params,
        )


def _migrate(bind, *, forward: bool) -> None:
    def direction(old: str, new: str) -> tuple[str, str]:
        return (old, new) if forward else (new, old)

    # The adapter, writeback target, and payload key share one name; the node differs.
    old, new = direction("quickbooks", "connector_write")
    old_node, new_node = direction("quickbooks_writeback", "connector_write")
    request_field, renamed_field = direction("entity", "record_type")
    convert = _to_generic if forward else _to_quickbooks

    # Operation types, then a revision describing each rewritten definition.
    type_ids = [
        row[0]
        for row in bind.execute(
            sa.text(
                "SELECT id FROM ontology_operation_type_definitions "
                "WHERE execution_adapter = :adapter"
            ),
            {"adapter": old},
        ).all()
    ]
    _rewrite_json_rows(
        bind,
        table="ontology_operation_type_definitions",
        column="adapter_config",
        where=f"execution_adapter = '{old}'",
        rewrite=lambda config: (convert(config or {}), {"adapter": new}),
        extra_set=", execution_adapter = :adapter",
    )
    for type_id in type_ids:
        bind.execute(
            sa.text(
                "INSERT INTO ontology_operation_type_revisions ("
                "id, tenant_id, project_id, project_branch_id, operation_type_id, "
                "revision, definition, definition_sha256, created_by, created_at) "
                "SELECT gen_random_uuid(), t.tenant_id, t.project_id, t.project_branch_id, t.id, "
                "COALESCE((SELECT max(r.revision) FROM ontology_operation_type_revisions r "
                "WHERE r.operation_type_id = t.id), 0) + 1, "
                f"d.definition, {_SHA256_SQL.format(definition='d.definition')}, NULL, now() "
                "FROM ontology_operation_type_definitions t "
                f"CROSS JOIN LATERAL (SELECT {_DEFINITION_SQL} AS definition) d "
                "WHERE t.id = :type_id"
            ),
            {"type_id": type_id},
        )

    # Runs carry the adapter config they were enqueued with.
    def run_result(result: dict[str, Any]) -> tuple[dict[str, Any], dict]:
        updated = dict(result)
        updated["adapter"] = new
        if isinstance(updated.get("config"), dict):
            updated["config"] = convert(updated["config"])
        return updated, {}

    _rewrite_json_rows(
        bind,
        table="ontology_operation_runs",
        column="result",
        where=f"result->>'adapter' = '{old}'",
        rewrite=run_result,
    )

    # Pipeline nodes and the run nodes that executed them.
    _rewrite_json_rows(
        bind,
        table="managed_pipeline_nodes",
        column="config",
        where=f"node_type = '{old_node}'",
        rewrite=lambda config: (convert(config or {}), {"node_type": new_node}),
        extra_set=", node_type = :node_type",
    )
    bind.execute(
        sa.text("UPDATE managed_pipeline_run_nodes SET node_type = :new WHERE node_type = :old"),
        {"new": new_node, "old": old_node},
    )

    # Version snapshots: a restored version must produce nodes this code accepts.
    def snapshot(value: dict[str, Any]) -> tuple[dict[str, Any], dict]:
        updated = dict(value)
        nodes = []
        for node in value.get("nodes") or []:
            if isinstance(node, dict) and node.get("node_type") == old_node:
                node = {**node, "node_type": new_node, "config": convert(node.get("config") or {})}
            nodes.append(node)
        updated["nodes"] = nodes
        return updated, {"fingerprint": _fingerprint(updated)}

    _rewrite_json_rows(
        bind,
        table="managed_pipeline_definition_versions",
        column="snapshot",
        where=(
            "EXISTS (SELECT 1 FROM jsonb_array_elements(snapshot->'nodes') AS n "
            f"WHERE n->>'node_type' = '{old_node}')"
        ),
        rewrite=snapshot,
        extra_set=", graph_fingerprint = :fingerprint",
    )

    # Writeback effects: target kind plus the record spec in payload and result.
    rows = bind.execute(
        sa.text(
            "SELECT id, payload, result FROM managed_pipeline_writeback_effects "
            "WHERE target_kind = :target"
        ),
        {"target": old},
    ).all()
    for row_id, payload, result in rows:
        new_payload = {key: value for key, value in (payload or {}).items() if key != old}
        if isinstance((payload or {}).get(old), dict):
            new_payload[new] = convert(payload[old])
        new_result = convert(result) if result else {}
        bind.execute(
            sa.text(
                "UPDATE managed_pipeline_writeback_effects SET target_kind = :target, "
                "payload = CAST(:payload AS jsonb), result = CAST(:result AS jsonb) "
                "WHERE id = :id"
            ),
            {
                "id": row_id,
                "target": new,
                "payload": json.dumps(new_payload),
                "result": json.dumps(new_result),
            },
        )

    # Provider receipts: the stored request spec and its replay hash.

    def receipt(request: dict[str, Any]) -> tuple[dict[str, Any], dict]:
        updated = {key: value for key, value in request.items() if key != request_field}
        updated[renamed_field] = request[request_field]
        return updated, {"hash": _receipt_hash(updated)}

    _rewrite_json_rows(
        bind,
        table="connector_writeback_receipts",
        column="request",
        where=f"request ? '{request_field}'",
        rewrite=receipt,
        extra_set=", request_hash = :hash",
    )


def _listed(values: tuple[str, ...]) -> str:
    return ",".join(f"'{value}'" for value in values)


def _replace_checks(bind, *, forward: bool) -> None:
    # Drop first so rewritten rows satisfy whatever is in force, then re-add
    # NOT VALID: the checks gate new writes, and every old row was rewritten.
    op.drop_constraint(
        "ck_ontology_operation_type_adapter", "ontology_operation_type_definitions", type_="check"
    )
    op.drop_constraint("ck_managed_pipeline_node_type", "managed_pipeline_nodes", type_="check")
    op.drop_constraint(
        "ck_managed_pipeline_writeback_target_kind",
        "managed_pipeline_writeback_effects",
        type_="check",
    )
    _migrate(bind, forward=forward)
    adapters = _listed((*_ADAPTERS, "connector_write" if forward else "quickbooks"))
    node_types = _listed((*_NODE_TYPES, "connector_write" if forward else "quickbooks_writeback"))
    targets = _listed((*_TARGETS, "connector_write" if forward else "quickbooks"))
    op.execute(
        "ALTER TABLE ontology_operation_type_definitions "
        "ADD CONSTRAINT ck_ontology_operation_type_adapter "
        f"CHECK (execution_adapter IN ({adapters})) NOT VALID"
    )
    op.execute(
        "ALTER TABLE managed_pipeline_nodes "
        "ADD CONSTRAINT ck_managed_pipeline_node_type "
        f"CHECK (node_type IN ({node_types})) NOT VALID"
    )
    op.execute(
        "ALTER TABLE managed_pipeline_writeback_effects "
        "ADD CONSTRAINT ck_managed_pipeline_writeback_target_kind "
        f"CHECK (target_kind IN ({targets})) NOT VALID"
    )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    _replace_checks(op.get_bind(), forward=True)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    _replace_checks(op.get_bind(), forward=False)
