import uuid
from collections import Counter

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    EntityIdentifierClaim,
    EntityResolutionCandidate,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.blocking import (
    _blocked_candidate_pairs_from_db,
)
from backend.modules.ontology.identity_resolution.runs.runs import _can_reuse_preflight_candidates
from backend.modules.ontology.identity_resolution.types import DEFAULT_HARD_NAMESPACES_BY_TYPE


def test_identifier_namespace_normalization_and_claim_extraction() -> None:
    assert ir.normalize_identifier_value("doi", "https://doi.org/10.1000/ABC") == "10.1000/abc"
    assert ir.normalize_identifier_value("orcid", "0000000218250097") == "0000-0002-1825-0097"
    assert ir.normalize_identifier_value("nct_id", "nct01234567") == "NCT01234567"
    assert (
        ir.normalize_identifier_value("url", "HTTPS://Example.COM/Article?A=1#section")
        == "https://example.com/Article?A=1"
    )

    publication_claims = ir.extract_identifier_claims_from_properties(
        entity_type_name="publication",
        properties={
            "DOI": "doi:10.1000/ABC",
            "identifiers": {"pmid": " 123456 "},
            "ignored_source_name": "ClinicalTrials.gov",
        },
    )
    publication_by_namespace = {claim.namespace_name: claim for claim in publication_claims}
    assert publication_by_namespace["doi"].normalized_value == "10.1000/abc"
    assert publication_by_namespace["pmid"].normalized_value == "123456"
    assert "nct_id" not in publication_by_namespace

    article_claims = ir.extract_identifier_claims_from_properties(
        entity_type_name="news_article",
        properties={
            "canonical_url": "HTTPS://Example.COM/Article?A=1#section",
        },
    )
    article_by_namespace = {claim.namespace_name: claim for claim in article_claims}
    assert article_by_namespace["url"].normalized_value == "https://example.com/Article?A=1"


def test_contract_validation_prevents_overlapping_hard_and_weak_namespaces() -> None:
    with pytest.raises(ir.InvalidResolutionContractError):
        ir.validate_resolution_contract(
            entity_type_name="publication",
            hard_identifier_namespaces=["doi"],
            weak_identifier_namespaces=["DOI"],
        )


def test_contract_validation_requires_hard_ids_for_deterministic_only() -> None:
    with pytest.raises(ir.InvalidResolutionContractError):
        ir.validate_resolution_contract(
            entity_type_name="publication",
            hard_identifier_namespaces=[],
            weak_identifier_namespaces=[],
            strategy="deterministic_only",
        )

    hard, weak, role_config, composite_key_config = ir.validate_resolution_contract(
        entity_type_name="derived_trial_evidence_record",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        strategy="disabled",
    )
    assert hard == []
    assert weak == []
    assert role_config == {}
    assert composite_key_config == {}


def test_contract_validation_bounds_auto_apply_confidence() -> None:
    with pytest.raises(
        ir.InvalidResolutionContractError,
        match="auto_apply_confidence must be in",
    ):
        ir.validate_resolution_contract(
            entity_type_name="organization",
            hard_identifier_namespaces=["ror_id"],
            weak_identifier_namespaces=[],
            strategy=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
            auto_apply_confidence=1.5,
        )

    hard, _weak, _role_config, _composite_key_config = ir.validate_resolution_contract(
        entity_type_name="organization",
        hard_identifier_namespaces=["ror_id"],
        weak_identifier_namespaces=[],
        strategy=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
        auto_apply_confidence=0.9,
    )
    assert hard == ["ror_id"]


def test_contract_validation_rejects_unknown_review_mode() -> None:
    with pytest.raises(ir.InvalidResolutionContractError, match="unknown review_mode"):
        ir.validate_resolution_contract(
            entity_type_name="organization",
            hard_identifier_namespaces=["ror_id"],
            weak_identifier_namespaces=[],
            strategy=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
            review_mode="bogus",
        )

    hard, _weak, _role_config, _composite_key_config = ir.validate_resolution_contract(
        entity_type_name="organization",
        hard_identifier_namespaces=["ror_id"],
        weak_identifier_namespaces=[],
        strategy=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
        review_mode="llm",
    )
    assert hard == ["ror_id"]


def test_contract_validation_requires_enabled_gate_when_gate_config_is_checked() -> None:
    with pytest.raises(
        ir.InvalidResolutionContractError,
        match="non-disabled contracts require activation_gate_config",
    ):
        ir.validate_resolution_contract(
            entity_type_name="organization",
            hard_identifier_namespaces=["ror_id"],
            weak_identifier_namespaces=[],
            strategy=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
            activation_gate_config={},
        )

    with pytest.raises(
        ir.InvalidResolutionContractError,
        match="non-disabled contracts cannot disable activation gates",
    ):
        ir.validate_resolution_contract(
            entity_type_name="organization",
            hard_identifier_namespaces=["ror_id"],
            weak_identifier_namespaces=[],
            strategy=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
            activation_gate_config={"enabled": False},
        )


def test_default_contract_creation_installs_activation_gates(
    db_session: Session,
    project: Project,
) -> None:
    contract = ir.ensure_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
    )

    assert contract.strategy == RESOLUTION_STRATEGY_PROBABILISTIC_AUTO
    assert contract.activation_gate_config == {
        "enabled": True,
        "fail_on_candidate_truncation": True,
        "max_hard_identifier_conflicts": 0,
        "max_divergent_composite_key_blocks": 0,
        "max_divergent_duplicate_block_size": 25,
        "max_duplicate_block_size": 200,
        "max_candidate_pairs_considered": 10_000_000,
    }

    disabled_gate = {"enabled": True, "max_candidate_pairs_considered": 1}
    assert ir.default_activation_gate_config_for_strategy("disabled", disabled_gate) == {}


def test_preflight_candidates_are_reusable_for_deterministic_contracts_only() -> None:
    deterministic_contract = EntityResolutionContract(
        project_id=uuid.uuid4(),
        entity_type_name="publication",
        hard_identifier_namespaces=["doi"],
        strategy=RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    )
    probabilistic_contract = EntityResolutionContract(
        project_id=uuid.uuid4(),
        entity_type_name="publication",
        hard_identifier_namespaces=["doi"],
        strategy=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    )
    action_counts = Counter({RESOLUTION_CANDIDATE_AUTO_MERGE: 1})
    candidates = [
        EntityResolutionCandidate(
            project_id=uuid.uuid4(),
            run_id=uuid.uuid4(),
            contract_id=uuid.uuid4(),
            contract_version=1,
            entity_type_name="publication",
            pair_key="left:right",
            source_kind="hard_identifier",
            action=RESOLUTION_CANDIDATE_AUTO_MERGE,
        )
    ]

    assert _can_reuse_preflight_candidates(
        contract=deterministic_contract,
        candidates=candidates,
        action_counts=action_counts,
    )
    assert not _can_reuse_preflight_candidates(
        contract=probabilistic_contract,
        candidates=candidates,
        action_counts=action_counts,
    )


def test_composite_key_config_validation_bounds() -> None:
    with pytest.raises(
        ir.InvalidResolutionContractError,
        match="no component of its own besides source_asset_id",
    ):
        ir.validate_resolution_contract(
            entity_type_name="regulatory_submission",
            hard_identifier_namespaces=[],
            weak_identifier_namespaces=[],
            composite_key_config={
                "keys": [
                    {
                        "name": "bad_key",
                        "scope": "source_asset",
                        "components": [{"kind": "source_asset_id"}],
                    }
                ]
            },
            strategy="deterministic_only",
        )

    with pytest.raises(ir.InvalidResolutionContractError, match="path cannot exceed"):
        ir.validate_resolution_contract(
            entity_type_name="regulatory_submission",
            hard_identifier_namespaces=[],
            weak_identifier_namespaces=[],
            identifier_role_config={"fda_application_number": "grouping_key"},
            composite_key_config={
                "keys": [
                    {
                        "name": "bad_path",
                        "components": [
                            {"kind": "identifier", "namespace": "fda_application_number"},
                            {
                                "kind": "property",
                                "path": [f"segment_{index}" for index in range(9)],
                            },
                        ],
                    }
                ]
            },
            strategy="deterministic_only",
        )


def test_same_name_people_block_for_review_but_do_not_auto_merge(
    db_session: Session,
    project: Project,
) -> None:
    left = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Jane Smith",
        aliases=[],
        properties={},
        mention_count=1,
    )
    right = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Jane  Smith",
        aliases=[],
        properties={},
        mention_count=1,
    )
    db_session.add_all([left, right])
    db_session.commit()

    blocked = _blocked_candidate_pairs_from_db(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        weak_namespaces=set(),
        max_block_size=10,
        max_candidate_pairs=100,
    )
    assert blocked.pair_keys == [ir.pair_key(left.id, right.id)]
    assert "orcid" in DEFAULT_HARD_NAMESPACES_BY_TYPE["person"]
    assert "canonical_name" not in DEFAULT_HARD_NAMESPACES_BY_TYPE["person"]


def test_large_same_name_block_is_capped_before_pair_generation(
    db_session: Session,
    project: Project,
) -> None:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Alex Lee",
            aliases=[],
            properties={},
            mention_count=1,
        )
        for _ in range(5)
    ]
    db_session.add_all(entities)
    db_session.commit()

    blocked = _blocked_candidate_pairs_from_db(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        weak_namespaces=set(),
        max_block_size=4,
        max_candidate_pairs=100,
    )

    assert blocked.pair_keys == []
    assert blocked.stats["oversized_name_blocks"] == 1


def test_identifier_claim_backfill_scopes_to_contract_entity_type(
    db_session: Session,
    project: Project,
) -> None:
    publication = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Trial publication",
        aliases=[],
        properties={"doi": "https://doi.org/10.1000/ABC"},
        mention_count=1,
    )
    trial = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="clinical_trial",
        canonical_name="Trial",
        aliases=[],
        properties={"study_url": "https://clinicaltrials.gov/study/NCT01234567"},
        mention_count=1,
    )
    db_session.add_all([publication, trial])
    db_session.commit()

    first = ir.backfill_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
    )
    second = ir.backfill_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
    )

    claims = db_session.exec(
        select(EntityIdentifierClaim)
        .where(col(EntityIdentifierClaim.project_id) == project.id)
        .order_by(col(EntityIdentifierClaim.namespace_name))
    ).all()
    assert first == 1
    assert second == 0
    assert [(claim.entity_type_name, claim.namespace_name) for claim in claims] == [
        ("publication", "doi")
    ]


def test_disabled_contract_skips_claims_candidates_and_revisions(
    db_session: Session,
    project: Project,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="derived_trial_evidence_record",
        canonical_name="Evidence row",
        aliases=[],
        properties={"doi": "10.1000/abc"},
        mention_count=1,
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="derived_trial_evidence_record",
        version=1,
        enabled=True,
        strategy="disabled",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
    )
    db_session.add(entity)
    db_session.add(contract)
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert result.graph_revision is None
    assert result.run.counts["identifier_claims_inserted"] == 0
    assert result.run.counts["candidates_stored"] == 0
    assert result.run.metadata_json["candidate_summary"]["strategy"] == "disabled"


def test_qa_sample_strategy_persists_bounded_review_samples(
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
) -> None:
    # Same-name organizations rule same_entity, but a qa_sample contract never
    # auto-merges: each same_entity verdict is held for review, so all three pairs
    # persist as review candidates.
    install_fake_adjudicator()
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name="Novo Nordisk",
            aliases=[],
            properties={},
            mention_count=1,
        )
        for _ in range(3)
    ]
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        enabled=True,
        strategy="qa_sample",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={
            "allow_sql_only_blocking": True,
            "max_block_size": 10,
            "max_candidate_pairs": 100,
        },
        qa_sample_size=1,
        activation_gate_config=ir.default_activation_gate_config_for_strategy("qa_sample"),
    )
    db_session.add_all(entities)
    db_session.add(contract)
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert result.run.counts["candidate_pairs_considered"] == 3
    assert result.run.counts["review_total"] == 3
    # Review candidates are never dropped to a qa_sample cap (never-drop pipeline
    # data); all three review-band pairs persist, so the count equals review_total.
    assert result.run.counts["review_samples_stored"] == 3
    assert result.run.counts["graph_changing_decisions"] == 0
    assert result.graph_revision is None
    assert [candidate.action for candidate in result.candidates] == ["review"] * 3
    probabilistic_summary = result.run.metadata_json["candidate_summary"]["probabilistic"]
    assert probabilistic_summary["source"] == "sql_blocked_candidate_pairs"
    assert probabilistic_summary["eligible_blocks"] == 1
    assert probabilistic_summary["candidate_entities_loaded"] == 3
    assert probabilistic_summary["candidate_pairs_truncated"] is False


def test_splink_blocking_config_clamps_oversized_blocks_loudly(
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
) -> None:
    install_fake_adjudicator()
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name="Novo Nordisk",
            aliases=[],
            properties={},
            mention_count=1,
        )
        for _ in range(2)
    ]
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        enabled=True,
        strategy="qa_sample",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={
            "allow_sql_only_blocking": True,
            "max_block_size": 10_000,
            "max_candidate_pairs": 100,
        },
        qa_sample_size=1,
        activation_gate_config=ir.default_activation_gate_config_for_strategy("qa_sample"),
    )
    db_session.add_all([*entities, contract])
    db_session.commit()

    # An over-ceiling max_block_size is no longer a hard config rejection; it is
    # clamped to the system ceiling at runtime with a loud warning, and any
    # blocks larger than the ceiling are surfaced as oversized_blocks rather than
    # silently exploding candidate generation. The run still completes.
    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )
    assert result.run is not None
    probabilistic_summary = result.run.metadata_json["candidate_summary"]["probabilistic"]
    assert "oversized_blocks" in probabilistic_summary
