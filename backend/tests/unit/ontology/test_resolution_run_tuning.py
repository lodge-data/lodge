from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution import InvalidResolutionContractError
from backend.modules.ontology.identity_resolution.runs.run_tuning import (
    effective_run_blocking_settings,
    validated_runtime_blocking_settings,
)
from backend.modules.ontology.identity_resolution.types import CandidateBuildResult


def _contract(project_id: uuid.UUID) -> EntityResolutionContract:
    return EntityResolutionContract(
        project_id=project_id,
        entity_type_name="*",
        version=4,
        splink_blocking_config={
            "blocking_rules": ["embedding_ann"],
            "embedding_model_version": "m2-test",
            "embedding_top_k": 64,
            "embedding_frontier_k": 5,
        },
    )


def test_child_pass_inherits_root_runtime_reservoir_ceiling() -> None:
    project_id = uuid.uuid4()
    contract = _contract(project_id)
    root = EntityResolutionRun(
        project_id=project_id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
        metadata_json={"runtime_tuning": {"embedding_reservoir_ceiling": 64}},
    )
    child = EntityResolutionRun(
        project_id=project_id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
        metadata_json={"resolution_cycle": {"cycle_run_id": str(root.id)}},
    )
    session = Mock()
    session.get.return_value = root

    settings = effective_run_blocking_settings(session, run=child, contract=contract)

    assert settings["embedding_reservoir_ceiling"] == 64
    assert settings["embedding_frontier_k"] == 5
    session.get.assert_called_once_with(EntityResolutionRun, root.id)


def test_runtime_ceiling_cannot_undercut_contract_reservoir() -> None:
    contract = _contract(uuid.uuid4())

    with pytest.raises(
        InvalidResolutionContractError,
        match="greater than or equal to embedding_top_k",
    ):
        validated_runtime_blocking_settings(
            contract=contract,
            embedding_reservoir_ceiling=63,
        )


def test_child_pass_rejects_a_cross_project_cycle_root() -> None:
    project_id = uuid.uuid4()
    contract = _contract(project_id)
    root = EntityResolutionRun(
        project_id=uuid.uuid4(),
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
        metadata_json={"runtime_tuning": {"embedding_reservoir_ceiling": 64}},
    )
    child = EntityResolutionRun(
        project_id=project_id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
        metadata_json={"resolution_cycle": {"cycle_run_id": str(root.id)}},
    )
    session = Mock()
    session.get.return_value = root

    with pytest.raises(ValueError, match="does not match its cycle root scope"):
        effective_run_blocking_settings(session, run=child, contract=contract)


def test_candidate_builder_passes_effective_run_settings_to_probabilistic_lane(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.modules.ontology.identity_resolution.candidates.run_candidates as builder

    project_id = uuid.uuid4()
    contract = _contract(project_id)
    contract.strategy = "probabilistic_auto"
    run = EntityResolutionRun(
        project_id=project_id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
    )
    expected = {"embedding_reservoir_ceiling": 64}
    captured: dict[str, object] = {}
    empty_result = CandidateBuildResult(candidates=[], stats={})

    monkeypatch.setattr(builder, "existing_specialization_pair_actions", lambda *a, **k: {})
    monkeypatch.setattr(builder, "protected_cannot_link_pair_actions", lambda *a, **k: {})
    monkeypatch.setattr(
        builder,
        "candidate_source_contract_policy",
        lambda *a, **k: SimpleNamespace(concrete_roles={}),
    )
    monkeypatch.setattr(builder, "wildcard_uses_concrete_source_contracts", lambda *a: False)
    monkeypatch.setattr(
        builder,
        "_hard_identifier_candidates_from_db",
        lambda *a, **k: empty_result,
    )
    monkeypatch.setattr(builder, "_composite_key_candidates_from_db", lambda *a, **k: empty_result)
    monkeypatch.setattr(builder, "_name_rule_candidates_from_db", lambda *a, **k: empty_result)
    monkeypatch.setattr(builder, "effective_run_blocking_settings", lambda *a, **k: expected)

    def _probabilistic(*args, **kwargs):
        captured["settings"] = kwargs["blocking_settings"]
        return empty_result

    monkeypatch.setattr(builder, "_probabilistic_candidates_from_db", _probabilistic)

    builder.build_candidate_results(
        Mock(),
        run=run,
        contract=contract,
        persist_candidates=True,
        include_probabilistic_candidates=True,
    )

    assert captured == {"settings": expected}
