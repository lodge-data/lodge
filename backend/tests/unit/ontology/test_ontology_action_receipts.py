from backend.core.agent.ontology_workspace.action_receipts import attach_action_receipt


def test_resolution_run_receipt_links_to_the_exact_project_wide_run() -> None:
    result = attach_action_receipt(
        {
            "ok": True,
            "run": {
                "id": "run-9",
                "entity_type_name": "basketball_team",
                "contract_version": 11,
                "status": "queued",
            },
        },
        action="start_resolution_run",
        workspace_id="workspace-1",
    )

    assert result["action_receipt"]["target"] == {
        "workspace_type": "ontology",
        "workspace_id": "workspace-1",
        "section": "resolution",
        "tab": "runs",
        "entity_type": "basketball_team",
        "run_id": "run-9",
    }
    assert result["action_receipt"]["details"][1] == {
        "label": "Run",
        "value": "run-9",
    }


def test_failed_mutation_does_not_claim_success() -> None:
    result = {"error": "not allowed"}

    assert (
        attach_action_receipt(
            result,
            action="configure_resolution",
            workspace_id="workspace-1",
        )
        == result
    )
    assert "action_receipt" not in result


def test_table_mapping_receipt_opens_extraction_sources() -> None:
    result = attach_action_receipt(
        {
            "ok": True,
            "mapping_id": "mapping-2",
            "datatable_id": "table-3",
        },
        action="create_table_mapping",
        workspace_id="workspace-1",
    )

    assert result["action_receipt"]["target"] == {
        "workspace_type": "ontology",
        "workspace_id": "workspace-1",
        "section": "extraction",
        "tab": "sources",
        "mapping_id": "mapping-2",
        "source_asset_kind": "datatable",
        "source_asset_id": "table-3",
    }


def test_mapping_purge_receipt_opens_the_mapping_cleanup_surface() -> None:
    result = attach_action_receipt(
        {
            "run_id": "preview-9",
            "mapping_id": "mapping-2",
            "datatable_id": "table-3",
            "mapping_name": "Old roster",
            "status": "queued",
        },
        action="preview_table_mapping_purge",
        workspace_id="workspace-1",
    )

    assert result["action_receipt"]["target"] == {
        "workspace_type": "ontology",
        "workspace_id": "workspace-1",
        "section": "extraction",
        "tab": "sources",
        "mapping_id": "mapping-2",
        "source_asset_kind": "datatable",
        "source_asset_id": "table-3",
    }


def test_rule_receipt_opens_automations() -> None:
    result = attach_action_receipt(
        {"ok": True, "rule": {"id": "rule-4", "name": "Escalate overdue"}},
        action="create_rule",
        workspace_id="workspace-1",
    )

    assert result["action_receipt"]["target"] == {
        "workspace_type": "ontology",
        "workspace_id": "workspace-1",
        "section": "automations",
        "rule_id": "rule-4",
    }
