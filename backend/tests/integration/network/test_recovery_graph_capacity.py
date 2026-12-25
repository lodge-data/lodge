"""The complete graph and output witnesses must share one fixed scratch budget."""
# ruff: noqa: F811

import uuid

import pytest

from backend.modules.ontology.tabular_mapping.materialization.recovery_graph_source import (
    source_relationship_graph,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source_proof import (
    SourceOutputProof,
)
from backend.tests.integration.ontology.test_certified_identity_delta import _row, native_case  # noqa: F401
from backend.tests.integration.network.test_recovery_graph_source import setup

pytestmark = pytest.mark.integration


def test_long_types_and_complete_output_proof_fit_the_original_budget(db_session, native_case):
    args = setup(db_session, native_case)
    relationship = args["resolved"][0].relationship
    relationship["relationship_type"] = "observed_" + "x" * 512
    args["mapping"].mapping_config = {
        **args["mapping"].mapping_config,
        "relationship_mappings": [relationship],
    }
    db_session.add(args["mapping"])
    db_session.commit()
    # 12,000 pairs share 100 entities; type text alone would exceed the 3 MiB graph cap.
    native_case[0](
        "snapshot",
        [
            {**_row(str(i), str(i % 100)), "region": str(i), "observed_at": "2026-01-01"}
            for i in range(12_000)
        ],
    )
    args["transaction_id"] = args["table"].live_transaction_id
    with source_relationship_graph(db_session, **args) as graph:
        assert graph.counts()["pairs"] == 12_000
        proof = SourceOutputProof(graph, lambda: None)
        bindings = [
            dict(
                row_key=key,
                entity_id=uuid.uuid4(),
                contribution_id=uuid.uuid4(),
                source_id=uuid.uuid4(),
            )
            for key in graph.source_keys()
        ]
        assert len(bindings) == 100
        proof.record_entity_page(bindings, [], "a" * 64)
        proof.verify_source_coverage(100)
        source = bindings[0]
        for start in range(0, 12_000, 2000):
            proof.record_relationship_page(
                [
                    dict(
                        id=str(uuid.UUID(int=i + 1)),
                        source=dict(
                            row_key=source["row_key"],
                            entity_id=source["entity_id"],
                            id=source["contribution_id"],
                        ),
                    )
                    for i in range(start, start + 2000)
                ],
                "b" * 64,
            )
        assert sum(1 for _ in proof.coverage("relationships")) == 12_000
        assert sum(page[2] for page in proof.relationship_pages()) == 12_000
        page_count = graph.db.execute("PRAGMA page_count").fetchone()[0]
        assert page_count <= (4 * 1024 * 1024 * 3 // 4) // 4096
