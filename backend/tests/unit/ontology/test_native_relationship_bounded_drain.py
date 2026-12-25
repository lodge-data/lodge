"""Real DuckDB checks for bounded native observation draining."""

import uuid
from types import SimpleNamespace

import duckdb
import pytest

from backend.modules.ontology.tabular_mapping.materialization import native_aggregate_relationships
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource


@pytest.mark.parametrize("separate_bundles", [False, True])
def test_native_drain_batches_observations_and_preserves_alignment(separate_bundles: bool) -> None:
    connection = duckdb.connect()
    store = SimpleNamespace(execute=connection.execute, connection=connection)
    store.execute(
        """
        CREATE TABLE lodge_relationship_observations AS
        SELECT
            'row-1'::VARCHAR AS row_key,
            '11111111-1111-1111-1111-111111111111'::UUID AS source_entity_id,
            '22222222-2222-2222-2222-222222222222'::UUID AS bundle_id,
            uuid() AS relationship_id,
            uuid() AS target_entity_id,
            uuid() AS evidence_id,
            (i % 3)::SMALLINT AS mapping_ordinal,
            NULL::TIMESTAMPTZ AS valid_from,
            NULL::TIMESTAMPTZ AS valid_to,
            FALSE AS invalid
        FROM range(5001) values(i)
        """
    )
    if separate_bundles:
        store.execute(
            "UPDATE lodge_relationship_observations SET row_key = relationship_id::VARCHAR"
        )
    expected = store.execute(
        """
        SELECT relationship_id::VARCHAR, target_entity_id::VARCHAR, evidence_id::VARCHAR,
               mapping_ordinal,
               valid_from, valid_to
        FROM lodge_relationship_observations
        ORDER BY row_key, mapping_ordinal, relationship_id
        """
    ).fetchall()
    fragments: list[dict[str, object]] = []
    result = SimpleNamespace(
        pending_tabular_relationship_bundle_values=[],
        pending_relationship_ids=set(),
        seen_relationship_ids=set(),
        observe_relationship_id=lambda relationship_id: result.seen_relationship_ids.add(
            relationship_id
        ),
    )

    batch_sizes = []

    def drain(current: SimpleNamespace) -> None:
        page = current.pending_tabular_relationship_bundle_values
        batch_sizes.append(sum(len(fragment["relationship_ids"]) for fragment in page))
        assert batch_sizes[-1] <= 5_000
        fragments.extend(dict(fragment) for fragment in page)
        current.pending_tabular_relationship_bundle_values.clear()

    try:
        count = native_aggregate_relationships._drain_bundles(
            store,
            result=result,
            mapping=SimpleNamespace(
                id=uuid.uuid4(),
                project_id=uuid.uuid4(),
            ),
            projection_envelope=SimpleNamespace(run_id=uuid.uuid4()),
            relationship_projection_envelope=SimpleNamespace(
                run_id=uuid.uuid4(), tenant_id=None, project_branch_id=None
            ),
            drain_batch=drain,
            source_rows=RowSource.from_list([]),
            progress_callback=lambda *_args: None,
        )
    finally:
        store.connection.close()

    assert count == (5_001 if separate_bundles else 1)
    assert batch_sizes == [5_000, 1]
    if not separate_bundles:
        assert [len(fragment["relationship_ids"]) for fragment in fragments] == [5_000, 1]
    assert sum(len(fragment["relationship_ids"]) for fragment in fragments) == 5_001
    assert all(
        len(fragment["relationship_ids"])
        == len(fragment["target_entity_ids"])
        == len(fragment["evidence_ids"])
        == len(fragment["mapping_ordinals"])
        == len(fragment["valid_from_values"])
        == len(fragment["valid_to_values"])
        for fragment in fragments
    )
    actual = [
        observation
        for fragment in fragments
        for observation in zip(
            fragment["relationship_ids"],
            fragment["target_entity_ids"],
            fragment["evidence_ids"],
            fragment["mapping_ordinals"],
            fragment["valid_from_values"],
            fragment["valid_to_values"],
        )
    ]
    assert actual == expected
