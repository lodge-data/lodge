from __future__ import annotations

import pytest

from backend.core.agent.workflow_automation.generation_agent_tasks import (
    _normalized_agent_output_contract,
)


def test_table_task_rejects_docx_acceptance_criteria() -> None:
    spec = {
        "output_contract": {
            "acceptance_criteria": [
                {
                    "kind": "min_table_rows_for_section",
                    "section": "enriched_profiles",
                    "min_rows": 204,
                }
            ]
        }
    }

    with pytest.raises(ValueError) as exc_info:
        _normalized_agent_output_contract(spec, index=0)

    message = str(exc_info.value)
    assert "supports DOCX structural checks only" in message
    assert "deterministic validation operation" in message


def test_table_task_allows_empty_docx_acceptance_criteria() -> None:
    contract = _normalized_agent_output_contract(
        {"output_contract": {"acceptance_criteria": []}},
        index=0,
    )

    assert contract == {"acceptance_criteria": []}
