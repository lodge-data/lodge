"""Schema fragment for starting a webhook-triggered run with trigger inputs."""

from __future__ import annotations


def _trigger_run_properties() -> dict:
    return {
        "trigger_inputs": {
            "type": "object",
            "description": (
                "For action=run on a workflow started by a webhook trigger: the "
                'trigger\'s field values, for example {"video_id": "<uuid>", '
                '"league": "mens"}. Starts a live run exactly as if that webhook '
                'had fired, so every {"$trigger": "<field>"} config value reads '
                "these inputs. Field names and types come from the trigger's "
                "payload_schema (query_workflow_automation shows it); a missing "
                "required field, an undeclared field, or a wrong type is refused "
                "by name. Cannot be combined with test_case_id or start_node_keys."
            ),
        },
        "trigger_key": {
            "type": "string",
            "description": (
                "With trigger_inputs: which webhook trigger to start. Needed only "
                "when the workflow has more than one enabled webhook trigger."
            ),
        },
    }
