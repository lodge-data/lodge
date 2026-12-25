"""Completion validation for agent rows consumed by governed actions."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from backend.modules.managed_pipelines.operation_row_filter import filter_operation_rows
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError


def validate_downstream_row_handoffs(
    contracts: list[dict[str, Any]],
    generated_assets: list[dict[str, Any]],
    inputs: list[dict[str, Any]] | None = None,
) -> None:
    """Require every agent-to-action handoff role and its declared row fields.

    A typed empty bundle is valid: scheduled workflows can legitimately have
    nothing to act on. Missing roles, malformed bundles, and malformed
    actionable rows are contract failures and must fail the producing agent
    node instead of surfacing later as a skipped action.
    """

    for contract in contracts:
        role = str(contract.get("input_role") or "ontology_entities").strip()
        consumer = str(contract.get("consumer_node_key") or "").strip()
        role_assets = [asset for asset in generated_assets if asset.get("role") == role]
        if not role_assets:
            offered_roles = sorted(
                {
                    str(asset.get("role")).strip()
                    for asset in generated_assets
                    if str(asset.get("role") or "").strip()
                }
            )
            offered_text = ", ".join(offered_roles) if offered_roles else "none"
            raise ManagedPipelineValidationError(
                f"agent output contract for downstream node {consumer!r} requires "
                f"typed row role {role!r}, but the agent offered roles: "
                f"{offered_text}. Deliver a CSV or JSON file with run_python "
                f"action='deliver_file' and role={role!r}; a chat response or "
                "ordinary file is not a governed action handoff."
            )

        rows = _handoff_rows(role_assets, role=role, consumer=consumer)
        actionable_rows = (
            filter_operation_rows({"row_filter": contract.get("row_filter")}, rows)
            if contract.get("row_filter") is not None
            else rows
        )
        _validate_required_fields(
            actionable_rows,
            required_fields=contract.get("required_row_fields"),
            role=role,
            consumer=consumer,
        )
        _validate_identity_continuity(
            actionable_rows,
            inputs=inputs or [],
            identity_fields=contract.get("identity_fields"),
            source_roles=contract.get("source_roles"),
            role=role,
            consumer=consumer,
        )


def _handoff_rows(
    assets: list[dict[str, Any]],
    *,
    role: str,
    consumer: str,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for asset in assets:
        raw_rows = asset.get("rows")
        if not isinstance(raw_rows, list) or any(not isinstance(row, dict) for row in raw_rows):
            raise ManagedPipelineValidationError(
                f"agent output role {role!r} for downstream node {consumer!r} "
                "must contain a rows array of objects"
            )
        rows.extend(raw_rows)
    return rows


def _validate_required_fields(
    rows: list[dict[str, Any]],
    *,
    required_fields: Any,
    role: str,
    consumer: str,
) -> None:
    fields = [str(field).strip() for field in required_fields or [] if str(field).strip()]
    missing_counts: dict[str, int] = defaultdict(int)
    for row in rows:
        for field in fields:
            value = row.get(field)
            if field not in row or value is None or (isinstance(value, str) and not value.strip()):
                missing_counts[field] += 1
    if not missing_counts:
        return
    details = ", ".join(
        f"{field} ({count} row{'s' if count != 1 else ''})"
        for field, count in sorted(missing_counts.items())
    )
    raise ManagedPipelineValidationError(
        f"agent output role {role!r} does not satisfy downstream node "
        f"{consumer!r}; missing required fields: {details}. Regenerate and "
        "deliver the typed row handoff before marking the agent task complete."
    )


def _validate_identity_continuity(
    rows: list[dict[str, Any]],
    *,
    inputs: list[dict[str, Any]],
    identity_fields: Any,
    source_roles: Any,
    role: str,
    consumer: str,
) -> None:
    fields = [str(field).strip() for field in identity_fields or [] if str(field).strip()]
    roles = {
        str(source_role).strip()
        for source_role in source_roles or []
        if str(source_role).strip()
    }
    if not fields or not roles:
        return
    if not rows:
        return
    source_rows: list[dict[str, Any]] = []
    for asset in inputs:
        if str(asset.get("role") or "").strip() not in roles:
            continue
        raw_rows = asset.get("rows")
        if isinstance(raw_rows, list):
            source_rows.extend(row for row in raw_rows if isinstance(row, dict))
    if not source_rows:
        raise ManagedPipelineValidationError(
            f"agent output role {role!r} for downstream node {consumer!r} "
            f"requires upstream identity rows from roles {sorted(roles)}, but none "
            "were supplied. Every agent-to-agent action handoff must be typed."
        )
    source_identities = {
        identity
        for row in source_rows
        if (identity := _identity(row, fields)) is not None
    }
    if len(source_identities) != len(source_rows):
        raise ManagedPipelineValidationError(
            f"upstream action handoff roles {sorted(roles)} contain missing or "
            f"duplicate identity fields {fields}; identity lineage is ambiguous"
        )
    output_identities = [_identity(row, fields) for row in rows]
    if any(identity is None for identity in output_identities):
        return  # The required-field gate reports the precise missing columns.
    complete_output_identities = [
        identity for identity in output_identities if identity is not None
    ]
    if len(set(complete_output_identities)) != len(complete_output_identities):
        raise ManagedPipelineValidationError(
            f"agent output role {role!r} contains duplicate identity fields {fields}"
        )
    additions = sorted(set(complete_output_identities) - source_identities)
    if additions:
        preview = ", ".join("/".join(identity) for identity in additions[:5])
        raise ManagedPipelineValidationError(
            f"agent output role {role!r} substituted or added identities not present "
            f"upstream for fields {fields}: {preview}. Agents may enrich or filter "
            "action rows, but may not replace the target set."
        )


def _identity(row: dict[str, Any], fields: list[str]) -> tuple[str, ...] | None:
    values: list[str] = []
    for field in fields:
        value = row.get(field)
        normalized = str(value or "").strip().casefold()
        if not normalized:
            return None
        values.append(normalized)
    return tuple(values)


__all__ = ["validate_downstream_row_handoffs"]
