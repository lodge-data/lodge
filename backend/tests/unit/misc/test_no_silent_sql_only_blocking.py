"""SQL-only blocking is never silent: injected, rejected, or explicitly opted out.

Product-test finding (entity-resolution benchmark, Jul 2026): a candidate-generating
contract without the embedding_ann lane ran "successfully" while generating
a fraction of the true candidate workload — cross-system name variants of
the same real-world entity never met the scorer. These tests pin the three
layers of the fix: contract-time injection, contract-time rejection, and
the run-time backstop for legacy rows.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.modules.ontology.identity_resolution.contracts_blocking import (
    ensure_semantic_blocking_lane,
    validate_blocking_config,
)
from backend.modules.ontology.identity_resolution.types_constants import (
    InvalidResolutionContractError,
)


class TestEnsureSemanticBlockingLane:
    def test_injects_lane_when_encoder_env_configured(self, monkeypatch) -> None:
        monkeypatch.setenv("LODGE_ENTITY_ENCODER_MODEL", "/models/encoder-v2")
        monkeypatch.setenv("LODGE_ENTITY_ENCODER_MODEL_VERSION", "encoder-v2")
        out = ensure_semantic_blocking_lane(
            None, strategy="probabilistic_auto", blocking_config={"max_block_size": 20}
        )
        assert "embedding_ann" in out["blocking_rules"]
        assert out["embedding_model_version"] == "encoder-v2"
        assert out["max_block_size"] == 20

    def test_rejects_when_no_encoder_available(self, monkeypatch) -> None:
        monkeypatch.delenv("LODGE_ENTITY_ENCODER_MODEL", raising=False)
        monkeypatch.delenv("LODGE_ENTITY_ENCODER_MODEL_VERSION", raising=False)
        with pytest.raises(InvalidResolutionContractError, match="SQL-only blocking"):
            ensure_semantic_blocking_lane(
                None, strategy="probabilistic_auto", blocking_config={}
            )

    def test_explicit_opt_out_is_honored(self, monkeypatch) -> None:
        monkeypatch.delenv("LODGE_ENTITY_ENCODER_MODEL", raising=False)
        out = ensure_semantic_blocking_lane(
            None,
            strategy="probabilistic_auto",
            blocking_config={"allow_sql_only_blocking": True},
        )
        assert "embedding_ann" not in (out.get("blocking_rules") or [])

    def test_deterministic_only_passes_through(self, monkeypatch) -> None:
        monkeypatch.delenv("LODGE_ENTITY_ENCODER_MODEL", raising=False)
        out = ensure_semantic_blocking_lane(
            None, strategy="deterministic_only", blocking_config={}
        )
        assert out == {}

    def test_existing_lane_untouched(self, monkeypatch) -> None:
        monkeypatch.delenv("LODGE_ENTITY_ENCODER_MODEL", raising=False)
        cfg = {
            "blocking_rules": ["canonical_name_normalized", "embedding_ann"],
            "embedding_model_version": "already-there",
        }
        assert ensure_semantic_blocking_lane(
            None, strategy="probabilistic_auto", blocking_config=cfg
        ) == cfg

    def test_flag_must_be_boolean(self) -> None:
        with pytest.raises(InvalidResolutionContractError, match="boolean"):
            validate_blocking_config({"allow_sql_only_blocking": "yes"})

    def test_rejection_names_the_fields_that_fix_it(self, monkeypatch) -> None:
        monkeypatch.delenv("LODGE_ENTITY_ENCODER_MODEL", raising=False)
        with pytest.raises(InvalidResolutionContractError) as raised:
            ensure_semantic_blocking_lane(
                None, strategy="probabilistic_auto", blocking_config={}
            )
        message = str(raised.value)
        assert "name_trigram" in message
        assert "allow_sql_only_blocking" in message

    def test_name_trigram_is_the_no_embedding_fuzzy_lane(self, monkeypatch) -> None:
        monkeypatch.delenv("LODGE_ENTITY_ENCODER_MODEL", raising=False)
        monkeypatch.delenv("LODGE_ENTITY_ENCODER_MODEL_VERSION", raising=False)
        cfg = {"blocking_rules": ["canonical_name_normalized", "name_trigram"]}
        assert (
            ensure_semantic_blocking_lane(None, strategy="probabilistic_auto", blocking_config=cfg)
            == cfg
        )

    def test_embedder_still_adds_ann_beside_name_trigram(self, monkeypatch) -> None:
        monkeypatch.setenv("LODGE_ENTITY_ENCODER_MODEL", "/models/encoder-v2")
        monkeypatch.setenv("LODGE_ENTITY_ENCODER_MODEL_VERSION", "encoder-v2")
        out = ensure_semantic_blocking_lane(
            None,
            strategy="probabilistic_auto",
            blocking_config={"blocking_rules": ["name_trigram"]},
        )
        assert out["blocking_rules"] == ["name_trigram", "embedding_ann"]

    @pytest.mark.parametrize("threshold", [0.1, 1.5, "0.5", True])
    def test_name_trigram_threshold_is_bounded(self, threshold) -> None:
        with pytest.raises(InvalidResolutionContractError, match="name_trigram_threshold"):
            validate_blocking_config(
                {"blocking_rules": ["name_trigram"], "name_trigram_threshold": threshold}
            )


class TestRunTimeBackstop:
    def _run_with_settings(self, settings: dict) -> None:
        from backend.modules.ontology.identity_resolution.candidates import (
            probabilistic_orchestration as po,
        )

        contract = SimpleNamespace(
            id=uuid.uuid4(),
            entity_type_name="*",
            splink_blocking_config=settings,
            candidate_storage_policy={},
        )
        run = SimpleNamespace(tenant_id=None, project_id=uuid.uuid4())
        po.probabilistic_candidates_from_db(
            None,  # session unused before the backstop fires
            run=run,
            contract=contract,
            pair_actions={},
            score_and_classify_pairs=lambda *a, **k: None,
            source_policy=SimpleNamespace(
                hard_namespaces=[],
                weak_namespaces=[],
                blocking_namespaces=set(),
                concrete_roles={},
                concrete_source_asset_conflicts={},
                concrete_strategies={},
                blocking_property_rules=[],
                concrete_property_rules={},
            ),
            include_sql_blocking=False,
        )

    def test_sql_only_run_is_refused(self) -> None:
        with pytest.raises(InvalidResolutionContractError, match="SQL-only blocking"):
            self._run_with_settings({"max_block_size": 10})

    def test_name_trigram_run_passes_the_backstop(self) -> None:
        with pytest.raises(AttributeError):
            self._run_with_settings({"blocking_rules": ["name_trigram"]})

    def test_opt_out_run_is_allowed(self) -> None:
        # Control flow must pass the backstop. The stub session (None)
        # then fails downstream in type-scope resolution, which is the
        # proof the guard did not fire: an AttributeError from session
        # use, not InvalidResolutionContractError from the backstop.
        with pytest.raises(AttributeError):
            self._run_with_settings(
                {"max_block_size": 10, "allow_sql_only_blocking": True}
            )



@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("name_trigram_top_k", 0),
        ("name_trigram_top_k", 51),
        ("name_trigram_top_k", 2.5),
        ("name_trigram_batch_size", 99),
        ("name_trigram_batch_size", 20_001),
    ],
)
def test_name_trigram_bounds_are_validated(key: str, value: object) -> None:
    with pytest.raises(InvalidResolutionContractError, match=key):
        validate_blocking_config({"blocking_rules": ["name_trigram"], key: value})


def test_name_trigram_lane_batches_sources_and_reports_each_batch() -> None:
    from backend.modules.ontology.identity_resolution.candidates.name_trigram_lane import (
        run_name_trigram_lane,
    )

    calls: list[tuple[str, object]] = []

    class Progress:
        def operation_start(self, operation, **kwargs):
            calls.append(("start", kwargs["total"]))

        def operation_progress_set(self, completed):
            calls.append(("done", completed))

        def operation_clear(self):
            calls.append(("clear", None))

    seen: list[tuple[int, int]] = []
    shards, added = run_name_trigram_lane(
        source_count=4_500,
        batch_size=2_000,
        process_shard=lambda index, count: (
            seen.append((index, count)) or SimpleNamespace(fresh_pair_count=index + 1)
        ),
        require_index=lambda count: calls.append(("index", count)),
        progress=Progress(),
    )

    assert (shards, added) == (3, 6)
    assert seen == [(0, 3), (1, 3), (2, 3)]
    assert calls == [
        ("index", 4_500),
        ("start", 3),
        ("done", 1),
        ("done", 2),
        ("done", 3),
        ("clear", None),
    ]


def test_large_name_trigram_search_requires_the_trigram_index() -> None:
    from backend.modules.ontology.identity_resolution.candidates.name_trigram_lane import (
        UNINDEXED_SOURCE_LIMIT,
        require_trigram_index,
    )

    class Session:
        def execute(self, _statement):
            return SimpleNamespace(scalar=lambda: False)

    require_trigram_index(Session(), UNINDEXED_SOURCE_LIMIT)
    with pytest.raises(InvalidResolutionContractError, match="idx_entities_name_trgm"):
        require_trigram_index(Session(), UNINDEXED_SOURCE_LIMIT + 1)
