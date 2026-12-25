"""Empty lift rules avoid fact enumeration without skipping old-output cleanup."""

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.modules.ontology.semantic_fact_lift import projector


@pytest.mark.parametrize("maintain_read_model", [False, True])
def test_empty_rule_iterator_still_cleans_current_and_predecessor_scopes(
    monkeypatch: pytest.MonkeyPatch, maintain_read_model: bool
) -> None:
    mapping = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    predecessor = uuid.uuid4()
    tenant_id = uuid.uuid4()
    session = Mock()
    cleanup = Mock(return_value=(1, 2, 3))
    maintenance = Mock(return_value=False)
    monkeypatch.setattr(projector, "cleanup_removed_mapping_scopes", cleanup)
    monkeypatch.setattr(projector.rel_storage, "maintain_semantic_lift_read_model", maintenance)

    def forbidden_fact_scan():
        raise AssertionError("an empty rule set must not scan fact IDs")
        yield uuid.uuid4()

    summary = projector.project_semantic_fact_lifts(
        session,
        mapping=mapping,
        tenant_id=tenant_id,
        relationship_projection_envelope=Mock(),
        fact_entity_ids=forbidden_fact_scan(),
        specs=iter(()),
        predecessor_mapping_ids=iter([predecessor]),
        maintain_read_model=maintain_read_model,
    )
    assert cleanup.call_count == 2
    for mapping_id in (mapping.id, predecessor):
        cleanup.assert_any_call(
            session,
            tenant_id=tenant_id,
            project_id=mapping.project_id,
            mapping_id=mapping_id,
            active_scope_pairs=set(),
        )
    assert summary.scopes_cleaned == 2
    assert summary.stale_relationship_contribution_count == 4
    assert summary.stale_relationship_edge_count == 6
    assert maintenance.call_count == int(maintain_read_model)


def test_rule_iterator_reuses_deduplicated_facts_for_every_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ids = [uuid.uuid4(), uuid.uuid4()]
    rules = [SimpleNamespace(key="first"), SimpleNamespace(key="second")]
    projected = Mock()
    monkeypatch.setattr(projector, "_project_one_spec", projected)
    monkeypatch.setattr(projector, "envelope_for_spec", Mock())
    monkeypatch.setattr(projector, "cleanup_removed_mapping_scopes", Mock(return_value=(0, 0, 0)))
    projector.project_semantic_fact_lifts(
        Mock(),
        mapping=SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4()),
        tenant_id=uuid.uuid4(),
        relationship_projection_envelope=Mock(),
        fact_entity_ids=iter([*ids, ids[0]]),
        specs=iter(rules),
        maintain_read_model=False,
    )
    assert projected.call_count == 2
    for call, spec in zip(projected.call_args_list, rules, strict=True):
        assert call.kwargs["spec"] is spec
        assert call.kwargs["fact_id_chunks"] == [ids]
