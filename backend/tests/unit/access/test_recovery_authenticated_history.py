"""Reclaimed-scratch admission cannot promote partial history into complete proof."""

from copy import deepcopy
from dataclasses import asdict
from uuid import uuid4

import pytest

from backend.modules.ontology.tabular_mapping.materialization.recovery_saved_entities import (
    require_authenticated_history,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
    RecoveryReadLimit,
)


def history():
    return dict(
        version=1,
        source_transaction_id=str(uuid4()),
        mapping_fingerprint="same",
        prepared_rows=129,
        graph_budget=dict(source=asdict(RecoveryReadLimit()), max_repairs=1000),
        entity_verification=dict(
            version=1,
            complete=True,
            entities=129,
            claims=129,
            pages=[
                dict(start=0, count=128, claims=128, digest="a" * 64),
                dict(start=128, count=1, claims=1, digest="b" * 64),
            ],
        ),
        graph_verification=dict(
            version=1,
            complete=True,
            source=dict(complete=True),
            entities=129,
            relationships=100,
            unresolved=29,
        ),
    )


def test_complete_history_preserves_exact_input_and_budgets():
    plan = history()
    before = deepcopy(plan)
    assert require_authenticated_history(plan) == dict(entities=129, claims=129)
    assert plan == before


@pytest.mark.parametrize(
    "damage",
    [
        "partial_entities",
        "partial_graph",
        "partial_source",
        "budget",
        "missing_page",
        "page_order",
        "digest",
        "claim_count",
        "graph_count",
        "kind",
        "repairs",
    ],
)
def test_partial_or_changed_history_cannot_admit_reconstruction(damage):
    plan = history()
    if damage.startswith("partial_"):
        target = {
            "partial_entities": plan["entity_verification"],
            "partial_graph": plan["graph_verification"],
            "partial_source": plan["graph_verification"]["source"],
        }[damage]
        target["complete"] = False
    elif damage == "budget":
        plan["graph_budget"]["source"]["seconds"] += 1
    elif damage == "missing_page":
        plan["entity_verification"]["pages"].pop()
    elif damage == "page_order":
        plan["entity_verification"]["pages"][1]["start"] = 127
    elif damage == "digest":
        plan["entity_verification"]["pages"][0]["digest"] = "unknown"
    elif damage == "claim_count":
        plan["entity_verification"]["claims"] = 128
    elif damage == "graph_count":
        plan["graph_verification"]["entities"] = 128
    elif damage == "kind":
        plan["kind"] = "source_timeline"
    else:
        plan["interval_repair"] = dict(changes=[{}], backups={})
    with pytest.raises(ValueError):
        require_authenticated_history(plan)
