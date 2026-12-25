from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.core.observability.sql_operation_counter import record_raw_sql_elapsed
from backend.modules.ontology.projection import runner

pytestmark = pytest.mark.unit


def test_stage7_resolution_is_attributed_before_core(monkeypatch: pytest.MonkeyPatch) -> None:
    policy = runner.ResolvedOntologyProjectionPolicy(
        policy_id="policy-1",
        mode=runner.PROJECTION_POLICY_IMMEDIATE,
        target_asset_key="tabular_ontology",
        stage_order=runner.DEFAULT_PROJECTION_STAGE_ORDER,
    )
    contract = SimpleNamespace(mode="entities_only", status="ready", to_dict=lambda: {})
    timings = {}
    tenant_id = uuid.uuid4()
    kwargs_seen: dict[str, object] = {}
    progress: list[tuple[str, int | None, int | None]] = []

    def resolve(*args: object, **kwargs: object) -> object:
        record_raw_sql_elapsed(0.01)
        return policy

    def compile_contract(*args: object, **kwargs: object) -> object:
        record_raw_sql_elapsed(0.02)
        return contract

    monkeypatch.setattr(runner, "resolve_projection_policy", resolve)
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.compile_ontology_contract",
        compile_contract,
    )

    def fake_materialize(*args, **kwargs):
        nonlocal timings
        timings = kwargs["stage_timings_sec"]
        kwargs_seen.update(kwargs)
        return "executed"

    monkeypatch.setattr(runner, "materialize_tabular_ontology_mapping", fake_materialize)
    result = runner.run_tabular_mapping_projection(
        SimpleNamespace(),
        mapping=SimpleNamespace(project_id=uuid.uuid4()),
        datatable=SimpleNamespace(id=uuid.uuid4()),
        tenant_id=tenant_id,
        actor_id=None,
        trigger_kind=runner.PROJECTION_TRIGGER_MANUAL,
        progress_callback=lambda stage, done, total: progress.append((stage, done, total)),
    )

    assert result == "executed"
    assert timings.item_counts == {
        "pre_core.resolve_projection_policy": 1,
        "pre_core.context_setup": 1,
        "pre_core.compile_ontology_contract": 1,
        "pre_core.total": 1,
    }
    assert [item[0] for item in progress] == [
        "pre_core.resolve_projection_policy",
        "pre_core.resolve_projection_policy",
        "pre_core.context_setup",
        "pre_core.compile_ontology_contract",
        "pre_core.compile_ontology_contract",
    ]
    assert [item[1:] for item in progress] == [(0, 2), (1, 2), (1, 2), (1, 2), (2, 2)]
    assert set(timings) == set(timings.calls)
    assert set(timings) == set(timings.thread_cpu_seconds)
    assert timings.db_calls == {
        "pre_core.compile_ontology_contract": 1,
        "pre_core.context_setup": 0,
        "pre_core.resolve_projection_policy": 1,
        "pre_core.total": 2,
    }
    assert kwargs_seen["tenant_id"] == tenant_id


def test_stage7_preserves_auth_scope_and_does_not_resolve_supplied_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = runner.ResolvedOntologyProjectionPolicy(
        policy_id="supplied-policy",
        mode=runner.PROJECTION_POLICY_MANUAL,
        target_asset_key="tabular_ontology",
        stage_order=runner.DEFAULT_PROJECTION_STAGE_ORDER,
    )
    contract = SimpleNamespace(mode="entities_only", status="ready", to_dict=lambda: {})
    tenant_id = uuid.uuid4()
    actor_id = uuid.uuid4()
    mapping = SimpleNamespace(project_id=uuid.uuid4())
    datatable = SimpleNamespace(id=uuid.uuid4())
    captured: dict[str, object] = {}

    def fail_policy_lookup(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a supplied policy must not be looked up again")

    monkeypatch.setattr(runner, "resolve_projection_policy", fail_policy_lookup)
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.compile_ontology_contract",
        lambda *args, **kwargs: contract,
    )

    def fake_materialize(*args: object, **kwargs: object) -> str:
        captured.update(kwargs)
        return "executed"

    monkeypatch.setattr(runner, "materialize_tabular_ontology_mapping", fake_materialize)
    assert (
        runner.run_tabular_mapping_projection(
            SimpleNamespace(),
            mapping=mapping,
            datatable=datatable,
            tenant_id=tenant_id,
            actor_id=actor_id,
            trigger_kind=runner.PROJECTION_TRIGGER_EVENT,
            policy=policy,
        )
        == "executed"
    )
    assert captured["tenant_id"] == tenant_id
    assert captured["actor_id"] == actor_id
    assert captured["projection_policy_id"] == policy.policy_id
    assert "pre_core.resolve_projection_policy" not in captured["stage_timings_sec"]


def test_stage7_resolution_exception_is_measured_and_core_is_not_entered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded: list[tuple[str, int | None]] = []
    core_called = False

    def record(_timings: object, name: str, _started: float, *, items: int | None = None) -> None:
        recorded.append((name, items))

    def fail_resolution(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("policy lookup failed")

    def fail_core(*_args: object, **_kwargs: object) -> str:
        nonlocal core_called
        core_called = True
        return "unexpected"

    monkeypatch.setattr(runner, "record_stage_timing", record)
    monkeypatch.setattr(runner, "resolve_projection_policy", fail_resolution)
    monkeypatch.setattr(runner, "materialize_tabular_ontology_mapping", fail_core)

    with pytest.raises(RuntimeError, match="policy lookup failed"):
        runner.run_tabular_mapping_projection(
            SimpleNamespace(),
            mapping=SimpleNamespace(project_id=uuid.uuid4()),
            datatable=SimpleNamespace(id=uuid.uuid4()),
            tenant_id=None,
            actor_id=None,
            trigger_kind=runner.PROJECTION_TRIGGER_MANUAL,
        )

    assert recorded == [("pre_core.resolve_projection_policy", 0)]
    assert not core_called


def test_stage7_setup_instrumentation_has_fixed_cardinality(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = runner.ResolvedOntologyProjectionPolicy(
        policy_id="policy-1",
        mode=runner.PROJECTION_POLICY_IMMEDIATE,
        target_asset_key="tabular_ontology",
        stage_order=runner.DEFAULT_PROJECTION_STAGE_ORDER,
    )
    contract = SimpleNamespace(mode="entities_only", status="ready", to_dict=lambda: {})
    stage_starts = 0

    def count_stage_starts() -> float:
        nonlocal stage_starts
        stage_starts += 1
        return 0.0

    monkeypatch.setattr(runner, "start_stage", count_stage_starts)
    monkeypatch.setattr(runner, "resolve_projection_policy", lambda *_args, **_kwargs: policy)
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.compile_ontology_contract",
        lambda *_args, **_kwargs: contract,
    )
    monkeypatch.setattr(runner, "materialize_tabular_ontology_mapping", lambda *_a, **_k: "done")

    for rows in (1, 10_000, 1_000_000):
        assert (
            runner.run_tabular_mapping_projection(
                SimpleNamespace(),
                mapping=SimpleNamespace(project_id=uuid.uuid4(), row_count=rows),
                datatable=SimpleNamespace(id=uuid.uuid4(), row_count=rows),
                tenant_id=None,
                actor_id=None,
                trigger_kind=runner.PROJECTION_TRIGGER_MANUAL,
            )
            == "done"
        )

    assert stage_starts == 12
