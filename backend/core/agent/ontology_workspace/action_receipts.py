"""Operator-facing receipts for successful Ontology Studio mutations."""

from __future__ import annotations

from typing import Any


def attach_action_receipt(
    result: Any,
    *,
    action: str,
    workspace_id: str,
) -> Any:
    if not isinstance(result, dict) or result.get("error"):
        return result
    receipt = _receipt(action, result, workspace_id)
    if receipt is not None:
        result["action_receipt"] = receipt
    return result


def _receipt(action: str, result: dict[str, Any], workspace_id: str) -> dict[str, Any] | None:
    target: dict[str, Any] = {
        "workspace_type": "ontology",
        "workspace_id": workspace_id,
    }
    details: list[dict[str, str]] = []
    title = action.replace("_", " ").capitalize()
    status = "Updated"

    if action == "bind_platform_model":
        title = "Published model bound"
        status = "Ready"
        target.update(section="resolution", tab="setup", model_id=result.get("model_id"))
        details.extend(
            _details(
                ("Model", result.get("model_id")),
                ("Publication", result.get("publication_id")),
                ("Serving profile", result.get("serving_profile_id")),
            )
        )
    elif action == "configure_resolution":
        entity_type = str(result.get("entity_type") or "")
        version = str(result.get("version") or "")
        title = "Resolution setup updated"
        status = "Configured"
        target.update(
            section="resolution",
            tab="setup",
            entity_type=entity_type,
            contract_id=str(result.get("contract_id") or ""),
        )
        details.extend(
            _details(
                ("Entity type", entity_type),
                ("Contract", f"v{version}" if version else ""),
                ("Threshold", result.get("auto_apply_confidence")),
                ("Review", result.get("review_mode")),
            )
        )
    elif action in {"start_resolution_run", "cancel_resolution_run"}:
        run = _object(result.get("run"))
        entity_type = str(run.get("entity_type_name") or "")
        title = "Resolution run started" if action.startswith("start") else "Resolution run updated"
        status = str(run.get("status") or "Queued").capitalize()
        target.update(
            section="resolution",
            tab="runs",
            entity_type=entity_type,
            run_id=str(run.get("id") or ""),
        )
        details.extend(
            _details(
                ("Entity type", entity_type),
                ("Run", run.get("id")),
                (
                    "Contract",
                    f"v{run.get('contract_version')}" if run.get("contract_version") else "",
                ),
            )
        )
    elif "extraction_batch" in action:
        batch = _object(result.get("batch"))
        title = "Extraction started" if action.startswith("start") else "Extraction updated"
        status = str(batch.get("status") or "Updated").capitalize()
        target.update(section="extraction", tab="runs", run_id=str(batch.get("id") or ""))
        details.extend(_details(("Scope", batch.get("scope_kind")), ("Batch", batch.get("id"))))
    elif "table_mapping" in action or action == "profile_table":
        title = {
            "create_table_mapping": "Ontology mapping configured",
            "materialize_table_mapping": "Ontology mapping run started",
            "profile_table": "Table profile created",
        }.get(action, "Ontology mapping updated")
        status = str(result.get("status") or "Configured").capitalize()
        if action == "create_table_mapping":
            target.update(
                section="extraction",
                tab="sources",
                mapping_id=str(result.get("mapping_id") or ""),
                source_asset_kind="datatable",
                source_asset_id=str(result.get("datatable_id") or ""),
            )
        elif action in {
            "preview_table_mapping_purge",
            "purge_table_mapping",
            "cancel_table_mapping_purge",
        }:
            target.update(
                section="extraction",
                tab="sources",
                mapping_id=str(result.get("mapping_id") or ""),
                source_asset_kind="datatable",
                source_asset_id=str(result.get("datatable_id") or ""),
            )
        elif result.get("run_id"):
            target.update(
                section="extraction",
                tab="runs",
                run_id=str(result.get("run_id")),
            )
        else:
            target.update(section="extraction", tab="runs")
        details.extend(
            _details(
                ("Mapping", result.get("name") or result.get("mapping_name")),
                ("Entity type", result.get("entity_type")),
                ("Run", result.get("run_id")),
            )
        )
    elif action.startswith(
        (
            "create_entity_type",
            "update_entity_type",
            "deprecate_entity_type",
            "undeprecate_entity_type",
        )
    ):
        entity = _object(result.get("entity_type"))
        entity_name = str(entity.get("name") or result.get("name") or "")
        title = "Entity type updated"
        status = "Configured"
        target.update(section="schema", tab="entity-types", entity_type=entity_name)
        details.extend(_details(("Entity type", entity_name)))
    elif action.startswith(
        (
            "create_relationship_type",
            "update_relationship_type",
            "deprecate_relationship_type",
            "undeprecate_relationship_type",
        )
    ):
        title = "Relationship type updated"
        status = "Configured"
        relationship = _object(result.get("relationship_type"))
        relationship_name = str(relationship.get("name") or result.get("name") or "")
        target.update(
            section="schema",
            tab="relationships",
            relationship_type=relationship_name,
        )
        details.extend(_details(("Relationship type", relationship_name)))
    elif action in {"create_rule", "set_rule_enabled"}:
        rule = _object(result.get("rule"))
        title = "Ontology rule updated"
        status = "Configured"
        target.update(section="automations", rule_id=str(rule.get("id") or ""))
        details.extend(_details(("Rule", rule.get("name"))))
    elif action in {"create_operation_type", "update_operation_type"}:
        title = "Action type updated"
        status = "Configured"
        target.update(section="actions", action_type=str(result.get("name") or ""))
        details.extend(_details(("Action", result.get("name"))))
    else:
        # A successful write still gets an audit receipt even when its owning
        # surface has no narrower deep-link contract yet.
        target.update(section="overview")

    return {
        "title": title,
        "status": status,
        "details": details,
        "target": target,
    }


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _details(*pairs: tuple[str, Any]) -> list[dict[str, str]]:
    return [
        {"label": label, "value": str(value)}
        for label, value in pairs
        if value is not None and str(value).strip()
    ]


__all__ = ["attach_action_receipt"]
