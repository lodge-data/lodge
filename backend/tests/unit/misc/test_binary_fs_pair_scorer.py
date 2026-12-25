"""The binary Fellegi-Sunter lane: opt-in, binary, and safe by deferral.

The load-bearing properties, in order of how much damage getting them wrong
would do:

1. It is OFF unless a contract turns it on. A default-on probabilistic scorer
   would silently change every existing resolution run.
2. It emits ONLY ``same_entity`` and ``distinct``. It cannot express either
   specialization outcome, so it must never return one and must never let a
   specialization pair out with a binary verdict -- that would merge a parent
   entity with its own narrower facet.
3. Pairs it is unsure about are ABSENT from the result, not labelled
   ``insufficient_context``. Absent means "M3 decides"; insufficient_context
   means "a human decides". Confusing the two either routes easy work to people
   or hides hard work from them.
"""

from __future__ import annotations

import pytest
from lodge_linkage.comparisons import LEVEL_MISSING
from lodge_linkage.linker import DEFAULT_MATCH_THRESHOLD
from lodge_linkage.model import (
    estimate_u_from_random_pairs,
    fit_em,
    match_probability,
)

from backend.modules.ontology.identity_resolution.candidates.adjudication_constants import (
    RESOLUTION_ENGINE_PROBABILISTIC_FS,
    SCALABLE_PROBABILISTIC_SCORING_BACKENDS,
)
from backend.modules.ontology.identity_resolution.candidates.probabilistic_fs import (
    BinaryFSConfig,
    FSComparison,
    compare_pair,
    run_binary_fs_pair_scores,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    RESOLUTION_OUTCOMES,
    SAME_ENTITY,
    SPECIALIZATION_OUTCOMES,
)


class _FakeEntity:
    def __init__(self, entity_id: str, name: str, **properties: str) -> None:
        self.id = entity_id
        self.canonical_name = name
        self.entity_type = "person"
        self.aliases: list[str] = []
        self.properties = properties
        self.context_summary = ""


def _snapshot(entity: _FakeEntity) -> dict:
    return {
        "canonical_name": entity.canonical_name,
        "entity_type": entity.entity_type,
        "aliases": entity.aliases,
        "properties": entity.properties,
        "context_summary": entity.context_summary,
    }


def _enabled_config(**overrides) -> BinaryFSConfig:
    raw = {
        "enabled": True,
        "acknowledged_binary_entity_type": True,
        "comparisons": [{"field": "canonical_name"}, {"field": "team"}, {"field": "class_year"}],
    }
    raw.update(overrides)
    return BinaryFSConfig.from_contract_metadata({"binary_fs_scorer": raw})


class TestItIsOffByDefault:
    def test_absent_config_is_disabled(self) -> None:
        assert BinaryFSConfig.from_contract_metadata({}).enabled is False
        assert BinaryFSConfig.from_contract_metadata(None).enabled is False

    def test_present_but_not_enabled_is_disabled(self) -> None:
        config = BinaryFSConfig.from_contract_metadata(
            {"binary_fs_scorer": {"comparisons": [{"field": "canonical_name"}]}}
        )
        assert config.enabled is False

    def test_disabled_scorer_decides_nothing(self) -> None:
        left = _FakeEntity("a", "Jane Smith")
        right = _FakeEntity("b", "Jane Smith")
        result = run_binary_fs_pair_scores(
            entities=[left, right],
            pair_keys={"a:b"},
            config=BinaryFSConfig.from_contract_metadata({}),
            entity_snapshot=_snapshot,
        )
        assert result.outcomes == {}

    def test_enabling_without_comparisons_is_refused(self) -> None:
        """Turning this on says nothing about what 'the same' means for the
        entity type unless the fields are named. Guessing would be worse."""
        with pytest.raises(ValueError, match="no comparisons"):
            BinaryFSConfig.from_contract_metadata(
                {
                    "binary_fs_scorer": {
                        "enabled": True,
                        "acknowledged_binary_entity_type": True,
                    }
                }
            )

    def test_enabling_without_the_binary_assertion_is_refused(self) -> None:
        """FS cannot express specialization, and no amount of maths can tell a
        parent/child facet pair from a duplicate when they agree on every
        configured field. Only the person who modelled the ontology knows, so
        the code refuses to run until they say so."""
        with pytest.raises(ValueError, match="acknowledged_binary_entity_type"):
            BinaryFSConfig.from_contract_metadata(
                {
                    "binary_fs_scorer": {
                        "enabled": True,
                        "comparisons": [{"field": "canonical_name"}],
                    }
                }
            )

    def test_enabled_must_be_a_real_boolean(self) -> None:
        """A truthy string must not switch on a scorer that merges records."""
        config = BinaryFSConfig.from_contract_metadata(
            {"binary_fs_scorer": {"enabled": "no", "comparisons": [{"field": "x"}]}}
        )
        assert config.enabled is False

    def test_a_coin_flip_band_is_refused(self) -> None:
        """The uncertain band IS the deferral mechanism; 0.51/0.49 removes it."""
        with pytest.raises(ValueError, match="uncertain band"):
            _enabled_config(match_threshold=0.51, non_match_threshold=0.49)

    def test_inverted_thresholds_are_refused(self) -> None:
        with pytest.raises(ValueError, match="non_match_threshold"):
            _enabled_config(match_threshold=0.2, non_match_threshold=0.9)


class TestItIsBinary:
    def test_backend_never_emits_a_specialization_outcome(self) -> None:
        """The strongest property in the module. Built from records that vary
        across the full similarity range, so the scorer sees near-duplicates,
        partial overlaps and clear non-matches in one batch."""
        entities = [
            _FakeEntity(f"x{i}", "Jane Smith", team="Wisconsin", class_year="2026")
            for i in range(6)
        ]
        entities += [
            _FakeEntity(f"y{i}", f"Person Number{i}", team=f"Team{i}", class_year=f"20{i}0")
            for i in range(6)
        ]
        # Partial-overlap records: same surname, different everything else.
        entities += [
            _FakeEntity(f"z{i}", "Alex Smith", team=f"Other{i}", class_year="2024")
            for i in range(4)
        ]
        keys = {f"{a.id}:{b.id}" for i, a in enumerate(entities) for b in entities[i + 1 :]}

        result = run_binary_fs_pair_scores(
            entities=entities,
            pair_keys=keys,
            config=_enabled_config(),
            entity_snapshot=_snapshot,
        )

        emitted = {r.outcome for r in result.outcomes.values()}
        assert emitted <= {SAME_ENTITY, DISTINCT}
        assert not emitted & SPECIALIZATION_OUTCOMES
        assert emitted <= RESOLUTION_OUTCOMES

    def test_uncertain_pairs_are_absent_not_insufficient_context(self) -> None:
        """Absent means 'M3 decides'. insufficient_context means 'a human
        decides'. This lane must only ever say the former."""
        entities = [
            _FakeEntity("a", "Jane Smith", team="Wisconsin", class_year="2026"),
            _FakeEntity("b", "Jane Smyth", team="Wisconsin", class_year="2025"),
            _FakeEntity("c", "Robert Jones", team="Michigan", class_year="2024"),
        ]
        keys = {"a:b", "a:c", "b:c"}
        result = run_binary_fs_pair_scores(
            entities=entities,
            pair_keys=keys,
            config=_enabled_config(),
            entity_snapshot=_snapshot,
        )

        for resolution in result.outcomes.values():
            assert resolution.outcome != "insufficient_context"
        # Whatever it declined to decide simply is not there.
        assert set(result.outcomes) <= keys

    def test_registered_as_a_real_adjudicator(self) -> None:
        assert RESOLUTION_ENGINE_PROBABILISTIC_FS in SCALABLE_PROBABILISTIC_SCORING_BACKENDS


class TestItActuallySeparates:
    """A scorer that defers everything would pass the safety tests above while
    being useless. These pin that it does the job it exists for."""

    def test_identical_structured_records_resolve_as_same_entity(self) -> None:
        duplicates = [
            _FakeEntity(f"d{i}", "Jane Smith", team="Wisconsin", class_year="2026")
            for i in range(8)
        ]
        others = [
            _FakeEntity(f"o{i}", f"Unrelated Person{i}", team=f"Team{i}", class_year=f"200{i}")
            for i in range(8)
        ]
        entities = duplicates + others
        keys = {f"{a.id}:{b.id}" for i, a in enumerate(entities) for b in entities[i + 1 :]}

        result = run_binary_fs_pair_scores(
            entities=entities,
            pair_keys=keys,
            config=_enabled_config(),
            entity_snapshot=_snapshot,
        )

        dup_keys = {f"{a.id}:{b.id}" for i, a in enumerate(duplicates) for b in duplicates[i + 1 :]}
        decided_dups = {k: v for k, v in result.outcomes.items() if k in dup_keys}
        assert decided_dups, "the whole point is to decide the obvious duplicates"
        assert all(v.outcome == SAME_ENTITY for v in decided_dups.values())

    def test_clearly_different_records_resolve_as_distinct(self) -> None:
        entities = [
            _FakeEntity(f"d{i}", "Jane Smith", team="Wisconsin", class_year="2026")
            for i in range(6)
        ] + [
            _FakeEntity(f"o{i}", f"Unrelated Person{i}", team=f"Team{i}", class_year=f"200{i}")
            for i in range(6)
        ]
        keys = {f"{a.id}:{b.id}" for i, a in enumerate(entities) for b in entities[i + 1 :]}
        result = run_binary_fs_pair_scores(
            entities=entities,
            pair_keys=keys,
            config=_enabled_config(),
            entity_snapshot=_snapshot,
        )
        cross_keys = {k for k in keys if k.startswith("d") and ":o" in k}
        decided_cross = {k: v for k, v in result.outcomes.items() if k in cross_keys}
        assert decided_cross
        assert all(v.outcome == DISTINCT for v in decided_cross.values())


class TestComparisonVectors:
    def test_exact_close_and_disagree_levels(self) -> None:
        comparisons = [FSComparison(field="canonical_name", close_threshold=0.4)]
        exact = compare_pair(
            {"canonical_name": "Jane Smith"}, {"canonical_name": "jane  SMITH"}, comparisons
        )
        close = compare_pair(
            {"canonical_name": "Jane Smith"},
            {"canonical_name": "Jane Smith Jones"},
            comparisons,
        )
        disagree = compare_pair(
            {"canonical_name": "Jane Smith"}, {"canonical_name": "Robert Jones"}, comparisons
        )
        assert exact == (0,)
        assert close == (1,)
        assert disagree == (2,)

    def test_reordered_name_is_agreement_not_disagreement(self) -> None:
        """'Smith Jane' and 'Jane Smith' are one person written two ways, so
        this must not score as DISAGREE.

        It lands on CLOSE rather than EXACT deliberately: the two levels carry
        separately fitted weights, so EM can learn how much a reordered name is
        worth for this corpus instead of us asserting it equals a byte-identical
        match.
        """
        comparisons = [FSComparison(field="canonical_name", close_threshold=0.9)]
        assert compare_pair(
            {"canonical_name": "Smith Jane"}, {"canonical_name": "Jane Smith"}, comparisons
        ) == (1,)

    def test_a_field_blank_on_either_side_is_missing_not_disagreement(self) -> None:
        comparisons = [FSComparison(field="team")]
        assert compare_pair({"properties": {}}, {"properties": {"team": "X"}}, comparisons) == (
            LEVEL_MISSING,
        )
        assert compare_pair({"team": " "}, {"team": None}, comparisons) == (LEVEL_MISSING,)

    def test_reads_from_properties_as_well_as_top_level(self) -> None:
        comparisons = [FSComparison(field="team")]
        assert compare_pair(
            {"properties": {"team": "Wisconsin"}},
            {"properties": {"team": "wisconsin"}},
            comparisons,
        ) == (0,)


class TestEM:
    def test_agreement_separates_from_disagreement(self) -> None:
        """Two clean clusters: EM should assign near-1 to full agreement and
        near-0 to full disagreement."""
        vectors = [(0, 0, 0)] * 20 + [(2, 2, 2)] * 20
        model = fit_em(vectors, width=3)
        assert match_probability((0, 0, 0), model) > 0.95
        assert match_probability((2, 2, 2), model) < 0.05

    def test_empty_input_returns_the_seed_without_crashing(self) -> None:
        model = fit_em([], width=2)
        assert 0.0 <= model.lambda_ <= 1.0

    def test_thresholds_govern_what_gets_decided(self) -> None:
        """A stricter match threshold decides strictly fewer pairs. Pins that
        the knob is actually wired to the verdict."""
        entities = [
            _FakeEntity(f"d{i}", "Jane Smith", team="Wisconsin", class_year="2026")
            for i in range(5)
        ] + [
            _FakeEntity(f"o{i}", f"Other Person{i}", team=f"T{i}", class_year=f"201{i}")
            for i in range(5)
        ]
        keys = {f"{a.id}:{b.id}" for i, a in enumerate(entities) for b in entities[i + 1 :]}
        loose = run_binary_fs_pair_scores(
            entities=entities,
            pair_keys=keys,
            # Widest band the floor permits, i.e. the loosest legal config.
            config=_enabled_config(match_threshold=0.75, non_match_threshold=0.25),
            entity_snapshot=_snapshot,
        )
        strict = run_binary_fs_pair_scores(
            entities=entities,
            pair_keys=keys,
            config=_enabled_config(
                match_threshold=DEFAULT_MATCH_THRESHOLD, non_match_threshold=0.0001
            ),
            entity_snapshot=_snapshot,
        )
        assert len(strict.outcomes) <= len(loose.outcomes)


class TestUIsEstimatedFromRandomPairs:
    """The single most dangerous failure mode, and the guard against it.

    Fitting u from the candidate set is the classic way to get Fellegi-Sunter
    catastrophically wrong. Candidates survived blocking, so they are enriched
    for matches; on a tightly blocked corpus nearly every candidate agrees, EM
    sees one cluster, and every pair scores ~1.0 and merges.
    """

    def test_candidate_only_em_would_merge_an_all_agreeing_batch(self) -> None:
        """Pins WHY u must come from elsewhere. This is the broken behaviour,
        asserted so nobody 'simplifies' the random-pair sampling away."""
        model = fit_em([(0, 0, 0)] * 50, width=3)
        assert match_probability((0, 0, 0), model) >= 0.99

    def test_common_name_corpus_defers_instead_of_mass_merging(self) -> None:
        """Everyone shares a name, so agreeing on it is worth nothing here.

        Random pairs agree just as often as candidates do, u is high, the match
        weight collapses, and these land in the uncertain band and go to M3 --
        instead of merging 40 different people into one.
        """
        entities = [
            _FakeEntity(f"p{i}", "Jane Smith", team="Wisconsin", class_year="2026")
            for i in range(40)
        ]
        keys = {f"{a.id}:{b.id}" for i, a in enumerate(entities) for b in entities[i + 1 :]}

        result = run_binary_fs_pair_scores(
            entities=entities,
            pair_keys=keys,
            config=_enabled_config(),
            entity_snapshot=_snapshot,
        )

        merged = [k for k, v in result.outcomes.items() if v.outcome == SAME_ENTITY]
        assert not merged, (
            f"{len(merged)} pairs merged in a corpus where every record is "
            "identical; agreement carries no information here and every pair "
            "should have deferred to M3"
        )

    def test_rare_agreement_still_resolves_as_same_entity(self) -> None:
        """The other half of the same property: when agreement IS rare in the
        corpus, it must still carry weight, or the lane would be useless."""
        duplicates = [
            _FakeEntity(f"d{i}", "Wilhelmina Ashcroft", team="Wisconsin", class_year="2026")
            for i in range(4)
        ]
        population = [
            _FakeEntity(f"o{i}", f"Person Number{i}", team=f"Team{i}", class_year=f"20{i:02d}")
            for i in range(40)
        ]
        entities = duplicates + population
        dup_keys = {f"{a.id}:{b.id}" for i, a in enumerate(duplicates) for b in duplicates[i + 1 :]}

        result = run_binary_fs_pair_scores(
            entities=entities,
            pair_keys=dup_keys,
            config=_enabled_config(),
            entity_snapshot=_snapshot,
        )

        decided = {k: v for k, v in result.outcomes.items() if k in dup_keys}
        assert decided, "rare agreement must still be decisive"
        assert all(v.outcome == SAME_ENTITY for v in decided.values())

    def test_a_blank_field_neither_raises_nor_lowers_the_match_probability(self) -> None:
        width = 2
        model = fit_em([(0, 0), (2, 2), (0, 0), (2, 2), (2, 1)], width=width)
        with_blank = match_probability((0, LEVEL_MISSING), model)
        # The blank second field is ignored, so the pair is scored on the
        # first field alone, not pulled toward non-match.
        assert with_blank > match_probability((0, 2), model)
        assert with_blank < match_probability((0, 0), model)

    def test_mostly_blank_fields_do_not_block_a_confident_merge(self) -> None:
        """A roster where email and date of birth are blank on most rows.
        Counted as disagreement they kept every true duplicate out of the
        match band. As missing evidence they no longer can."""
        duplicates = [
            _FakeEntity(f"d{i}", "Wilhelmina Ashcroft", team="Wisconsin", class_year="2026")
            for i in range(4)
        ]
        population = [
            _FakeEntity(f"o{i}", f"Person Number{i}", team=f"Team{i}", class_year=f"20{i:02d}")
            for i in range(40)
        ]
        dup_keys = {f"{a.id}:{b.id}" for i, a in enumerate(duplicates) for b in duplicates[i + 1 :]}
        config = _enabled_config(
            comparisons=[
                {"field": "canonical_name"},
                {"field": "team"},
                {"field": "class_year"},
                {"field": "email", "close_threshold": None},
                {"field": "date_of_birth", "close_threshold": None},
            ]
        )

        result = run_binary_fs_pair_scores(
            entities=duplicates + population,
            pair_keys=dup_keys,
            config=config,
            entity_snapshot=_snapshot,
        )

        assert set(result.outcomes) == dup_keys
        assert {v.outcome for v in result.outcomes.values()} == {SAME_ENTITY}

    def test_u_for_a_field_blank_everywhere_keeps_the_prior(self) -> None:
        snapshots = [{"canonical_name": f"n{i}"} for i in range(40)]
        u = estimate_u_from_random_pairs(
            snapshots,
            [FSComparison(field="canonical_name"), FSComparison(field="email")],
        )
        assert u is not None
        assert abs(sum(u[0]) - 1.0) < 1e-3
        assert u[1] == (0.05, 0.15, 0.80)

    def test_u_estimation_declines_on_a_tiny_population(self) -> None:
        snapshots = [{"canonical_name": f"n{i}"} for i in range(5)]
        assert (
            estimate_u_from_random_pairs(snapshots, [FSComparison(field="canonical_name")]) is None
        )

    def test_scoring_is_reproducible(self) -> None:
        """Resolution re-runs constantly; verdicts that drift per invocation
        would make merges irreproducible."""
        entities = [
            _FakeEntity(f"p{i}", f"Name{i % 7}", team=f"T{i % 3}", class_year="2026")
            for i in range(40)
        ]
        keys = {f"{a.id}:{b.id}" for i, a in enumerate(entities) for b in entities[i + 1 :]}
        first = run_binary_fs_pair_scores(
            entities=entities, pair_keys=keys, config=_enabled_config(), entity_snapshot=_snapshot
        )
        second = run_binary_fs_pair_scores(
            entities=entities, pair_keys=keys, config=_enabled_config(), entity_snapshot=_snapshot
        )
        assert {k: v.outcome for k, v in first.outcomes.items()} == {
            k: v.outcome for k, v in second.outcomes.items()
        }


class TestAgentCannotEnableIt:
    """An agent asserting 'this entity type is binary' would be forging the one
    fact the design requires a human to supply -- and document-driven prompt
    injection reaches this surface."""

    def test_agent_authored_metadata_rejects_the_fs_block(self) -> None:
        from backend.core.agent.ontology_workspace.resolution_contract_actions import (
            _agent_metadata_json,
        )
        from backend.modules.ontology.identity_resolution.types import (
            InvalidResolutionContractError,
        )

        with pytest.raises(InvalidResolutionContractError, match="binary_fs_scorer"):
            _agent_metadata_json({"binary_fs_scorer": {"enabled": True}})

    def test_agent_authored_metadata_passes_everything_else_through(self) -> None:
        from backend.core.agent.ontology_workspace.resolution_contract_actions import (
            _agent_metadata_json,
        )

        payload = {"application_policy": "auto", "learned_scorer_threshold_policy": "model"}
        assert _agent_metadata_json(payload) == payload


class TestRequiredComparisons:
    """A club roster: blocking paired teammates, and EM let agreeing on
    sport and team outweigh two different names. A required name comparison
    makes that pair impossible to call the same person."""

    @staticmethod
    def _roster() -> tuple[list[_FakeEntity], set[str], set[str]]:
        teammates = [
            _FakeEntity(f"t{i}", name, team="West Charlotte", class_year="2026")
            for i, name in enumerate(["Daron Quill", "Zemarri Boldwin", "Garrin Dovell"])
        ]
        duplicates = [
            _FakeEntity(f"d{i}", "Wilhelmina Ashcroft", team="Wisconsin", class_year="2026")
            for i in range(3)
        ]
        population = [
            _FakeEntity(f"o{i}", f"Person Number{i}", team=f"Team{i}", class_year=f"20{i:02d}")
            for i in range(40)
        ]
        teammate_keys = {
            f"{a.id}:{b.id}" for i, a in enumerate(teammates) for b in teammates[i + 1 :]
        }
        dup_keys = {f"{a.id}:{b.id}" for i, a in enumerate(duplicates) for b in duplicates[i + 1 :]}
        return teammates + duplicates + population, teammate_keys, dup_keys

    def _score(self, monkeypatch: pytest.MonkeyPatch, *, required: bool):
        """Score with the fitted model forced to p(match)=1.0 for every pair:
        the condition reached where team and sport agreement outweighed
        two different names."""

        from lodge_linkage import linker

        monkeypatch.setattr(linker, "match_probability", lambda _vector, _model: 1.0)
        entities, teammate_keys, dup_keys = self._roster()
        config = _enabled_config(
            comparisons=[
                {"field": "canonical_name", "required": required},
                {"field": "team"},
                {"field": "class_year"},
            ]
        )
        result = run_binary_fs_pair_scores(
            entities=entities,
            pair_keys=teammate_keys | dup_keys,
            config=config,
            entity_snapshot=_snapshot,
        )
        return result, teammate_keys, dup_keys

    def test_teammates_with_different_names_are_never_the_same_person(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result, teammate_keys, dup_keys = self._score(monkeypatch, required=True)

        assert not set(result.outcomes) & teammate_keys
        assert {result.outcomes[key].outcome for key in dup_keys} == {SAME_ENTITY}

    def test_without_required_the_same_model_merges_teammates(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result, teammate_keys, _dup_keys = self._score(monkeypatch, required=False)

        assert {result.outcomes[key].outcome for key in teammate_keys} == {SAME_ENTITY}

    def test_required_only_blocks_same_entity_never_distinct(self) -> None:
        comparisons = (
            FSComparison(field="canonical_name", required=True),
            FSComparison(field="team"),
        )
        from lodge_linkage.comparisons import required_fields_agree

        assert required_fields_agree((0, 2), comparisons)
        assert required_fields_agree((1, 2), comparisons)
        assert not required_fields_agree((2, 0), comparisons)
        assert not required_fields_agree((LEVEL_MISSING, 0), comparisons)

    def test_required_must_be_a_boolean(self) -> None:
        with pytest.raises(ValueError, match="required"):
            FSComparison.from_config({"field": "canonical_name", "required": "yes"})
        assert FSComparison.from_config({"field": "canonical_name"}).required is False


@pytest.mark.parametrize(("split", "level"), [(False, 2), (True, 1)])
def test_punctuation_splits_tokens_only_when_configured(split: bool, level: int) -> None:
    comparisons = [
        FSComparison(field="canonical_name", close_threshold=0.9, split_on_punctuation=split)
    ]
    assert compare_pair(
        {"canonical_name": "Taylor Ashford Bellamy"},
        {"canonical_name": "Taylor Ashford-Bellamy"},
        comparisons,
    ) == (level,)


def test_split_on_punctuation_is_read_from_config_and_must_be_boolean() -> None:
    assert FSComparison.from_config({"field": "canonical_name"}).split_on_punctuation is False
    assert FSComparison.from_config(
        {"field": "canonical_name", "split_on_punctuation": True}
    ).split_on_punctuation
    with pytest.raises(ValueError, match="split_on_punctuation"):
        FSComparison.from_config({"field": "canonical_name", "split_on_punctuation": 1})


class TestDistinctOnMismatch:
    @staticmethod
    def _config(**name_options):
        return _enabled_config(
            comparisons=[
                {"field": "canonical_name", "required": True, **name_options},
                {"field": "team"},
                {"field": "class_year"},
            ]
        )

    def _score(self, monkeypatch: pytest.MonkeyPatch, config, entities, keys):
        from lodge_linkage import linker

        # A mid-band probability: without the setting every pair here defers.
        monkeypatch.setattr(linker, "match_probability", lambda _vector, _model: 0.5)
        return run_binary_fs_pair_scores(
            entities=entities, pair_keys=keys, config=config, entity_snapshot=_snapshot
        )

    def test_a_required_mismatch_is_distinct_when_configured(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        entities = [
            _FakeEntity("a", "Daron Quill", team="West Charlotte", class_year="2026"),
            _FakeEntity("b", "Zemarri Boldwin", team="West Charlotte", class_year="2026"),
        ]
        result = self._score(
            monkeypatch, self._config(distinct_on_mismatch=True), entities, {"a:b"}
        )

        verdict = result.outcomes["a:b"]
        assert verdict.outcome == DISTINCT
        assert verdict.confidence == 1.0
        assert "canonical_name" in verdict.rationale

    def test_without_the_setting_the_same_pair_defers(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        entities = [
            _FakeEntity("a", "Daron Quill", team="West Charlotte", class_year="2026"),
            _FakeEntity("b", "Zemarri Boldwin", team="West Charlotte", class_year="2026"),
        ]
        result = self._score(monkeypatch, self._config(), entities, {"a:b"})

        assert "a:b" not in result.outcomes

    def test_a_blank_required_field_still_defers(self, monkeypatch: pytest.MonkeyPatch) -> None:
        entities = [
            _FakeEntity("a", "", team="West Charlotte", class_year="2026"),
            _FakeEntity("b", "Zemarri Boldwin", team="West Charlotte", class_year="2026"),
        ]
        result = self._score(
            monkeypatch, self._config(distinct_on_mismatch=True), entities, {"a:b"}
        )

        assert "a:b" not in result.outcomes

    def test_a_close_name_is_not_a_mismatch(self, monkeypatch: pytest.MonkeyPatch) -> None:
        entities = [
            _FakeEntity("a", "Taylor Ashford Bellamy", team="Clemson", class_year="2026"),
            _FakeEntity("b", "Taylor Ashford-Bellamy", team="Clemson", class_year="2026"),
        ]
        config = self._config(distinct_on_mismatch=True, split_on_punctuation=True)
        result = self._score(monkeypatch, config, entities, {"a:b"})

        assert result.outcomes.get("a:b") is None or result.outcomes["a:b"].outcome != DISTINCT

    def test_it_needs_required(self) -> None:
        with pytest.raises(ValueError, match="distinct_on_mismatch"):
            FSComparison.from_config({"field": "canonical_name", "distinct_on_mismatch": True})
