import uuid

from backend.models.pipelines import ManagedPipelineNodeSpec
from backend.modules.managed_pipelines.validation.service import (
    normalize_draft_node_specs,
)


def test_legacy_agent_output_config_is_normalized_for_future_updates() -> None:
    node = ManagedPipelineNodeSpec(
        node_key="agent-find-prospects",
        node_type="agent_run",
        config={
            "agent_task_id": "11111111-1111-1111-1111-111111111111",
            "delivery_instruction": "deliver_file",
            "output_asset_kind": "datatable",
            "output_format": "json",
            "output_role": "outreach_candidates",
        },
    )

    [normalized] = normalize_draft_node_specs([node])

    assert normalized.config == {
        "agent_task_id": "11111111-1111-1111-1111-111111111111",
        "row_output_role": "outreach_candidates",
    }


def test_existing_canonical_agent_output_role_wins_over_legacy_alias() -> None:
    node = ManagedPipelineNodeSpec(
        node_key="agent-find-prospects",
        node_type="agent_run",
        config={
            "agent_task_id": "11111111-1111-1111-1111-111111111111",
            "row_output_role": "canonical_rows",
            "output_role": "legacy_rows",
        },
    )

    [normalized] = normalize_draft_node_specs([node])

    assert normalized.config["row_output_role"] == "canonical_rows"
    assert "output_role" not in normalized.config


def test_obsolete_conversation_mode_does_not_block_workflow_repair() -> None:
    [normalized] = normalize_draft_node_specs(
        [
            ManagedPipelineNodeSpec(
                node_key="qualify",
                node_type="agent_run",
                config={
                    "agent_task_id": str(uuid.uuid4()),
                    "conversation_mode": "new",
                },
            )
        ]
    )

    assert "conversation_mode" not in normalized.config
