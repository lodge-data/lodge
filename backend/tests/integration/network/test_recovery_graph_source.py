"""Full source graph comparison uses normal identity and date semantics."""
# ruff: noqa: F811

import uuid
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.recovery_graph_source import (
    source_relationship_graph,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
    RecoveryReadLimit,
)
from backend.modules.ontology.tabular_mapping.materialization.unresolved_targets_tally import (
    UnresolvedTargetTally,
)
from backend.tests.integration.ontology.test_certified_identity_delta import _row, native_case  # noqa: F401

pytestmark = pytest.mark.integration


def setup(session, native_case, *, explicit=True, policy=None):
    commit, _, mapping, table = native_case
    commit(
        "snapshot",
        [
            {**_row("one", "A"), "observed_at": "2026-01-01"},
            {**_row("two", "A"), "observed_at": "2026-01-03"},
            {**_row("three", "B"), "region": None},
        ],
    )
    target = SimpleNamespace(
        datatable_id=uuid.uuid4(),
        status="active",
        project_id=mapping.project_id,
        tenant_id=mapping.tenant_id,
        project_branch_id=mapping.project_branch_id,
    )
    rel = dict(
        relationship_type="observed_in",
        source_columns=["region"],
        target_identity_columns=["name"],
        target_datatable_id=str(target.datatable_id),
        **(
            {"valid_from_column": "observed_at", "valid_to_column": "observed_at"}
            if explicit
            else {}
        ),
    )
    if policy is not None:
        rel["unresolved_target_policy"] = policy
    mapping.mapping_config = {
        **mapping.mapping_config,
        "row_filter": None,
        "aggregation": "time_series",
        "relationship_mappings": [rel],
        "time_series_properties": [{"timestamp_column": "observed_at"}],
    }
    session.add(mapping)
    session.commit()
    validation = MappingValidation(
        entity_type="account",
        identity_columns=["account_id"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[rel],
        aggregation="time_series",
        time_series_properties=[{"timestamp_column": "observed_at"}],
    )
    item = SimpleNamespace(
        relationship=rel,
        target_mapping=target,
        target_identity_types={"name": "TEXT"},
        join_targets=None,
    )
    return dict(
        mapping=mapping,
        table=table,
        validation=validation,
        resolved=[item],
        transaction_id=table.live_transaction_id,
        check_cancel=lambda: None,
        audit={},
        limits=RecoveryReadLimit(),
        scratch_bytes=4 * 1024 * 1024,
    )


def observation(args, *, source="A", target="NA"):
    return dict(
        source={"row_key": _row_key(args["table"].id, {"account_id": source})},
        target={
            "row_key": _row_key(args["resolved"][0].target_mapping.datatable_id, {"name": target})
        },
        relationship_type="observed_in",
    )


@pytest.mark.parametrize("policy", [None, "skip"])
@pytest.mark.parametrize("explicit", [False, True])
def test_complete_source_graph_merges_duplicate_pairs_with_exact_date_semantics(
    db_session, native_case, explicit, policy
):
    args = setup(db_session, native_case, explicit=explicit, policy=policy)
    with source_relationship_graph(db_session, **args) as graph:
        assert args["audit"]["complete"]
        assert graph.counts() == {"pairs": 1, "matched": 0, "unmatched": 1}
        assert set(graph.source_keys()) == {
            _row_key(args["table"].id, {"account_id": key}) for key in ("A", "B")
        }
        assert list(graph.ordered_source_pages(page_size=1)) == [
            [(index, _row_key(args["table"].id, {"account_id": key}))]
            for index, key in enumerate(("A", "B"))
        ]
        low, high = graph.match_page([observation(args)])[0]
        assert low == datetime(2026, 1, 1, tzinfo=timezone.utc)
        assert high == datetime(
            2026,
            1,
            3,
            23 if explicit else 0,
            59 if explicit else 0,
            59 if explicit else 0,
            999999 if explicit else 0,
            tzinfo=timezone.utc,
        )
        assert list(graph.remaining()) == []
        assert graph.counts() == {"pairs": 1, "matched": 1, "unmatched": 0}
    assert not db_session.dirty


@pytest.mark.parametrize("policy", ["create", {"mode": "scoped_entity"}, True])
def test_source_graph_refuses_unsupported_unresolved_target_policy(db_session, native_case, policy):
    args = setup(db_session, native_case, policy=policy)
    with pytest.raises(ValueError, match="cannot certify this relationship definition"):
        with source_relationship_graph(db_session, **args):
            pytest.fail("Unsupported unresolved-target policy must not certify source outputs")
    assert not args["audit"]["complete"]


def test_missing_pair_is_retained_with_canonical_unresolved_key(db_session, native_case):
    args = setup(db_session, native_case)
    with source_relationship_graph(db_session, **args) as graph:
        rows = list(graph.remaining(page_size=1))
        assert len(rows) == len(rows[0]) == 1
        tally = UnresolvedTargetTally()
        tally.record(
            row_key=observation(args)["source"]["row_key"],
            relationship_type="observed_in",
            target_identity={"name": "NA"},
        )
        assert rows[0][0]["unresolved"] in tally.pending_keys
        assert graph.counts()["unmatched"] == 1


@pytest.mark.parametrize("damage", ["extra", "duplicate", "type"])
def test_source_graph_rejects_extra_or_duplicate_output(db_session, native_case, damage):
    args = setup(db_session, native_case)
    with source_relationship_graph(db_session, **args) as graph:
        row = observation(args, target="wrong" if damage == "extra" else "NA")
        if damage == "duplicate":
            graph.match_page([row])
        elif damage == "type":
            row["relationship_type"] = "different"
        with pytest.raises(ValueError, match="absent from source or repeated"):
            graph.match_page([row])


def test_source_graph_cancellation_cannot_certify_partial_scan(db_session, native_case):
    args = setup(db_session, native_case)

    def cancelled():
        raise RuntimeError("cancelled")

    args["check_cancel"] = cancelled
    with pytest.raises(RuntimeError, match="cancelled"):
        with source_relationship_graph(db_session, **args):
            pytest.fail("Cancelled graph must never become available")
    assert not args["audit"]["complete"]


@pytest.mark.parametrize(
    "case", ["matched", "missing_edge", "unrecorded", "recorded", "extra_key", "extra_source"]
)
def test_remainder_requires_source_coverage_and_proven_absent_targets(
    db_session, project, monkeypatch, case
):
    from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunKey
    from backend.modules.ontology.tabular_mapping.materialization.recovery_graph_source import (
        verify_source_graph_remainder,
    )
    from backend.tests.integration.ontology.test_recovery_relationship_evidence import seed

    args, _, _ = seed(db_session, project, monkeypatch)
    from sqlalchemy import text

    source = db_session.execute(
        text("""
        SELECT row_key FROM tabular_materialization_run_entities
        WHERE run_id=CAST(:id AS uuid) AND generation=CAST(:generation AS uuid)
    """),
        {"id": args["plan"]["checkpoint_run_id"], "generation": args["plan"]["scratch_generation"]},
    ).scalar_one()
    missing = dict(source=source, kind="observed_with", target="0" * 64, unresolved="1" * 64)
    if case == "missing_edge":
        missing["target"] = source
    if case in {"recorded", "extra_key"}:
        db_session.add(
            TabularMaterializationRunKey(
                run_id=uuid.UUID(args["plan"]["checkpoint_run_id"]),
                generation=uuid.UUID(args["plan"]["scratch_generation"]),
                kind="unresolved_target",
                key=missing["unresolved"],
                is_new=False,
            )
        )
        db_session.commit()
    # The source compiler/matcher is tested against real Parquet above; this
    # fixture supplies its result to exercise the production evidence boundary.
    unmatched = case not in {"matched", "extra_key", "extra_source"}
    graph = SimpleNamespace(
        source_keys=lambda: iter([source] if case != "extra_source" else [source, "f" * 64]),
        remaining=lambda: iter([[missing]] if unmatched else []),
        counts=lambda: {"matched": 0 if unmatched else 1},
    )
    call = {key: args[key] for key in ("mapping", "table", "plan", "resolved", "check_cancel")}
    if case in {"matched", "recorded"}:
        result = verify_source_graph_remainder(db_session, graph=graph, **call)
        assert result == {
            "entities": 1,
            "relationships": 0 if unmatched else 1,
            "unresolved": 1 if unmatched else 0,
        }
    else:
        with pytest.raises(
            ValueError,
            match={
                "missing_edge": "target exists",
                "unrecorded": "unresolved evidence",
                "extra_key": "unresolved ledger",
                "extra_source": "Source identities",
            }[case],
        ):
            verify_source_graph_remainder(db_session, graph=graph, **call)


@pytest.mark.parametrize("damage", ["scope", "definition", "blank", "target_scope"])
def test_graph_refuses_changed_or_foreign_definition(db_session, native_case, damage):
    args = setup(db_session, native_case)
    if damage == "scope":
        args["mapping"].datatable_id = uuid.uuid4()
    elif damage == "target_scope":
        args["resolved"][0].target_mapping.tenant_id = uuid.uuid4()
    elif damage == "definition":
        args["validation"] = replace(args["validation"], time_series_properties=[])
    else:
        args["mapping"].mapping_config = {
            **args["mapping"].mapping_config,
            "allow_blank_identity_values": True,
        }
    args["audit"]["complete"] = True
    with db_session.no_autoflush, pytest.raises(ValueError):
        with source_relationship_graph(db_session, **args):
            pytest.fail("Invalid source contract must be refused")
    assert not args["audit"]["complete"]


def test_source_graph_enforces_disk_budget(db_session, native_case):
    import sqlite3

    args = setup(db_session, native_case)
    commit = native_case[0]
    commit("snapshot", [_row(str(index), str(index)) for index in range(12000)])
    args["transaction_id"] = args["table"].live_transaction_id
    args["scratch_bytes"] = 1024 * 1024
    with pytest.raises(sqlite3.OperationalError, match="full"):
        with source_relationship_graph(db_session, **args):
            pytest.fail("Oversized source graph must not escape its disk budget")
    assert not args["audit"]["complete"]


def test_source_graph_refuses_lossy_target_identity_conversion(db_session, native_case):
    args = setup(db_session, native_case)
    args["resolved"][0].target_identity_types = {"name": "INTEGER"}
    with pytest.raises(ValueError, match="lossy target identity"):
        with source_relationship_graph(db_session, **args):
            pytest.fail("Lossy source target must not become a different relationship")
    assert not args["audit"]["complete"]


@pytest.mark.parametrize("side", ["source", "target"])
def test_observation_memo_keeps_signed_float_identity_hashes_distinct(
    db_session, native_case, side
):
    import pyarrow as pa

    from backend.modules.ontology.tabular_mapping.materialization.recovery_graph_source import (
        _observations,
    )

    args = setup(db_session, native_case)
    target = args["resolved"][0]
    target.relationship["relationship_type"] = 'observed_"\\\u00e9'
    if side == "target":
        target.target_identity_types = {"name": "DOUBLE"}
    rows = [
        {
            "account_id": value if side == "source" else "A",
            "region": value if side == "target" else "NA",
            "observed_at": "2026-01-01",
        }
        for value in (-0.0, 0.0)
    ]
    sources, observations = _observations(
        args["table"], args["validation"], args["resolved"], pa.Table.from_pylist(rows)
    )
    assert len(sources) == (2 if side == "source" else 1)
    assert len(observations) == 2
    expected = {
        bytes.fromhex(
            _row_key(
                args["table"].id if side == "source" else target.target_mapping.datatable_id,
                {"account_id" if side == "source" else "name": value},
            )
        )
        for value in (-0.0, 0.0)
    }
    assert len(expected) == 2
    assert {row[0 if side == "source" else 2] for row in observations} == expected
    for row in rows:
        source_key = _row_key(args["table"].id, {"account_id": row["account_id"]})
        target_key = _row_key(target.target_mapping.datatable_id, {"name": row["region"]})
        observed = next(
            value
            for value in observations
            if value[0].hex() == source_key and value[2].hex() == target_key
        )
        tally = UnresolvedTargetTally()
        tally.record(
            row_key=_row_key(args["table"].id, {"account_id": row["account_id"]}),
            relationship_type=target.relationship["relationship_type"],
            target_identity={"name": row["region"]},
        )
        assert tally.pending_keys == {observed[-1].hex()}


def test_observation_memo_preserves_escaped_target_and_source_keys(db_session, native_case):
    import pyarrow as pa

    from backend.modules.ontology.tabular_mapping.materialization.recovery_graph_source import (
        _observations,
    )

    args = setup(db_session, native_case)
    rows = [
        {"account_id": source, "region": 'N"A\\\u00e9\n', "observed_at": "2026-01-01"}
        for source in ('A"\u00e9', 'A"\u00e9', "B")
    ]
    _, observations = _observations(
        args["table"], args["validation"], args["resolved"], pa.Table.from_pylist(rows)
    )
    assert len(observations) == 2
    for row in rows:
        source = _row_key(args["table"].id, {"account_id": row["account_id"]})
        observed = next(value for value in observations if value[0].hex() == source)
        tally = UnresolvedTargetTally()
        tally.record(
            row_key=source,
            relationship_type="observed_in",
            target_identity={"name": row["region"]},
        )
        assert tally.pending_keys == {observed[-1].hex()}
    assert observations[0] != observations[1]


@pytest.mark.parametrize("identity", ["1", 1, True])
def test_batch_union_preserves_composite_identities_and_interval_extrema(
    db_session, native_case, identity
):
    import pyarrow as pa

    from backend.modules.ontology.tabular_mapping.materialization.recovery_graph_source import (
        _observations,
    )

    args = setup(db_session, native_case)
    args["validation"] = replace(args["validation"], identity_columns=["account_id", "season"])
    rows = [
        {"account_id": identity, "season": season, "region": region, "observed_at": date}
        for season in (2025, 2026)
        for region in ("NA", None)
        for date in ("2026-01-03", "2026-01-01", "2026-01-02", "2026-01-03")
    ]
    sources, observations = _observations(
        args["table"], args["validation"], args["resolved"], pa.Table.from_pylist(rows)
    )
    expected = {
        _row_key(args["table"].id, {"account_id": identity, "season": season})
        for season in (2025, 2026)
    }
    assert {source[0].hex() for source in sources} == expected
    assert {row[0].hex() for row in observations} == expected
    assert len(observations) == 2
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    low = int((datetime(2026, 1, 1, tzinfo=timezone.utc) - epoch).total_seconds()) * 1_000_000
    high = int((datetime(2026, 1, 4, tzinfo=timezone.utc) - epoch).total_seconds()) * 1_000_000 - 1
    for source, _, _, actual_low, actual_high, unresolved in observations:
        assert (actual_low, actual_high) == (low, high)
        tally = UnresolvedTargetTally()
        tally.record(
            row_key=source.hex(), relationship_type="observed_in", target_identity={"name": "NA"}
        )
        assert tally.pending_keys == {unresolved.hex()}


def test_compact_relationship_kinds_preserve_distinct_pairs_and_unresolved_keys(
    db_session,
    native_case,
):
    args = setup(db_session, native_case)
    original = args["resolved"][0]
    names = ["z" * 240, 'a_"\\é', "observed_in"]
    relationships = [dict(original.relationship, relationship_type=name) for name in names]
    args["resolved"] = [
        SimpleNamespace(**{**vars(original), "relationship": rel}) for rel in relationships
    ]
    args["validation"] = replace(args["validation"], relationship_mappings=relationships)
    args["mapping"].mapping_config = {
        **args["mapping"].mapping_config,
        "relationship_mappings": relationships,
    }
    db_session.add(args["mapping"])
    db_session.commit()
    with source_relationship_graph(db_session, **args) as graph:
        assert graph.counts() == {"pairs": 3, "matched": 0, "unmatched": 3}
        remaining = [row for page in graph.remaining() for row in page]
        assert [row["kind"] for row in remaining] == sorted(names)
        assert graph.db.execute("SELECT DISTINCT typeof(kind) FROM observations").fetchall() == [
            ("integer",)
        ]
        for row in remaining:
            tally = UnresolvedTargetTally()
            tally.record(
                row_key=row["source"], relationship_type=row["kind"], target_identity={"name": "NA"}
            )
            assert tally.pending_keys == {row["unresolved"]}
        # Identical endpoints with different types must remain independently matchable.
        graph.match_page([dict(observation(args), relationship_type=names[0])])
        assert {row["kind"] for page in graph.remaining() for row in page} == set(names[1:])
        with pytest.raises(ValueError, match="absent from source or repeated"):
            graph.match_page([dict(observation(args), relationship_type=names[0])])
        graph.match_page([dict(observation(args), relationship_type=name) for name in names[1:]])
        assert graph.counts() == {"pairs": 3, "matched": 3, "unmatched": 0}
