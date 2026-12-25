"""The name-rule lane must settle ruled groups WITHOUT calling the adjudicator."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_NAME_RULE_ADJUDICATE,
    RESOLUTION_NAME_RULE_SAME_ENTITY,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.common import _choose_keeper, _entities_by_id
from backend.modules.ontology.identity_resolution.name_rules import (
    InvalidNameRuleError,
    _name_rule_candidates_from_db,
    alias_candidates,
    apply_name_rules,
    name_group_report,
    name_rules_for,
)
from backend.modules.ontology.identity_resolution.types import pair_key

pytestmark = pytest.mark.integration

ETYPE = "organization"


def _entities(session: Session, project: Project, name: str, count: int) -> list[Entity]:
    rows = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            canonical_name=name,
            entity_type=ETYPE,
            context_summary=f"{name} mention {index}",
        )
        for index in range(count)
    ]
    session.add_all(rows)
    session.flush()
    return rows


def _rule(
    session: Session,
    project: Project,
    name: str,
    decision: str,
) -> EntityResolutionContract:
    contract, _applied = apply_name_rules(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ETYPE,
        changes=[{"name": name, "decision": decision}],
    )
    return contract


def _run(session: Session, project: Project) -> EntityResolutionRun:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ETYPE,
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
    )
    session.add(contract)
    session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=ETYPE,
        status=RESOLUTION_RUN_RUNNING,
    )
    session.add(run)
    session.flush()
    return run


def test_ruled_group_emits_spanning_links_and_claims_every_pair(
    db_session: Session, project: Project
) -> None:
    """Five records -> four links, and the group is closed to the adjudicator."""

    _entities(db_session, project, "CIA", 5)
    run = _run(db_session, project)
    contract = _rule(db_session, project, "CIA", RESOLUTION_NAME_RULE_SAME_ENTITY)

    pair_actions: dict[str, str] = {}
    result = _name_rule_candidates_from_db(
        db_session,
        run=run,
        contract=contract,
        pair_actions=pair_actions,
        persist_candidates=True,
    )

    # A spanning star, not the 10 pairwise comparisons the model would face.
    assert result.stats["auto_merge"] == 4
    assert result.stats["pairwise_avoided"] == 10
    assert len(result.candidates) == 4
    assert {candidate.action for candidate in result.candidates} == {
        RESOLUTION_CANDIDATE_AUTO_MERGE
    }
    assert all(candidate.source_kind == "name_rule" for candidate in result.candidates)
    # Claiming is the mechanism: the probabilistic lane only scores keys that
    # are NOT already in pair_actions. The links are a star, but the CLAIM has
    # to be the whole clique -- all 10 pairs -- or the 6 non-keeper pairs are
    # still scored while `pairwise_avoided` reports them as avoided. On the archive
    # corpus that gap sent byte-identical KUBARK records to the adjudicator,
    # which ruled two of them `distinct` at 0.6 confidence.
    assert len(pair_actions) == 10
    assert set(pair_actions.values()) == {RESOLUTION_CANDIDATE_AUTO_MERGE}
    keeper_pairs = {candidate.pair_key for candidate in result.candidates}
    assert keeper_pairs < set(pair_actions), "claim must exceed the emitted links"


def test_unruled_and_adjudicate_names_are_left_for_the_model(
    db_session: Session, project: Project
) -> None:
    """`adjudicate` is a recorded rejection, not a merge instruction."""

    _entities(db_session, project, "Headquarters", 4)
    _entities(db_session, project, "Office of Security", 3)
    run = _run(db_session, project)
    contract = _rule(db_session, project, "Headquarters", RESOLUTION_NAME_RULE_ADJUDICATE)

    pair_actions: dict[str, str] = {}
    result = _name_rule_candidates_from_db(
        db_session,
        run=run,
        contract=contract,
        pair_actions=pair_actions,
        persist_candidates=True,
    )

    assert result.candidates == []
    assert pair_actions == {}


def test_a_prior_cannot_link_outranks_the_name_rule(db_session: Session, project: Project) -> None:
    """A statement about these two records beats a statement about the name."""

    rows = _entities(db_session, project, "CIA", 3)
    run = _run(db_session, project)
    contract = _rule(db_session, project, "CIA", RESOLUTION_NAME_RULE_SAME_ENTITY)

    # The lane chooses its keeper by record quality, so the test must ask the
    # same helper rather than assume the lowest id -- otherwise the "protected"
    # pair may not be an edge the lane would draw at all.
    lookup = _entities_by_id(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ETYPE,
        entity_ids={row.id for row in rows},
    )
    ids = sorted(lookup, key=str)
    keeper = _choose_keeper(lookup, ids, contract=contract)
    protected = pair_key(keeper, next(i for i in ids if i != keeper))
    pair_actions = {protected: RESOLUTION_CANDIDATE_CANNOT_LINK}

    result = _name_rule_candidates_from_db(
        db_session,
        run=run,
        contract=contract,
        pair_actions=pair_actions,
        persist_candidates=True,
    )

    # A star cannot honour a pairwise constraint: keeping the other edges would
    # still unite the blocked record with the rest through the keeper. So the
    # whole group falls through to the adjudicator instead of partially merging.
    assert pair_actions[protected] == RESOLUTION_CANDIDATE_CANNOT_LINK
    assert result.candidates == []
    assert result.stats["deferred_groups"] == ["cia"]
    assert result.stats["auto_merge"] == 0


def test_rule_matches_case_and_punctuation_variants_of_its_own_group(
    db_session: Session, project: Project
) -> None:
    """Rules key on the normalised name, so case and spacing variants are one group."""

    _entities(db_session, project, "U.S. Embassy", 2)
    _entities(db_session, project, "u.s.  embassy", 2)
    run = _run(db_session, project)
    # Approved from a differently-cased spelling than any stored record.
    contract = _rule(db_session, project, "U.S. EMBASSY", RESOLUTION_NAME_RULE_SAME_ENTITY)

    result = _name_rule_candidates_from_db(
        db_session,
        run=run,
        contract=contract,
        pair_actions={},
        persist_candidates=True,
    )

    # All four normalise to "u s embassy": one group, three links.
    assert result.stats["auto_merge"] == 3


def test_abbreviation_variants_are_NOT_one_group(db_session: Session, project: Project) -> None:
    """`U.S.` normalises to "u s"; `US` stays "us". They are different groups.

    Worth pinning: a reviewer approving "U.S. Embassy" is NOT also ruling
    "US Embassy", and assuming otherwise would silently leave half the records
    unruled while the report showed the name as settled.
    """

    _entities(db_session, project, "U.S. Embassy", 2)
    _entities(db_session, project, "US Embassy", 2)
    run = _run(db_session, project)
    contract = _rule(db_session, project, "U.S. Embassy", RESOLUTION_NAME_RULE_SAME_ENTITY)

    result = _name_rule_candidates_from_db(
        db_session,
        run=run,
        contract=contract,
        pair_actions={},
        persist_candidates=True,
    )

    # Only the two "u s embassy" records are ruled; "us embassy" still goes to
    # the adjudicator, which is where an alias decision belongs.
    assert result.stats["auto_merge"] == 1


def test_report_ranks_by_cost_and_marks_existing_rules(
    db_session: Session, project: Project
) -> None:
    """Ranking is by pairs, so a bigger group outranks a merely frequent one."""

    _entities(db_session, project, "CIA", 10)
    _entities(db_session, project, "FBI", 4)
    _run(db_session, project)
    contract = _rule(db_session, project, "CIA", RESOLUTION_NAME_RULE_SAME_ENTITY)

    report = name_group_report(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ETYPE,
        limit=10,
        rules=name_rules_for(contract),
    )

    names = [group["display_name"] for group in report["groups"]]
    assert names[0] == "CIA"
    top = report["groups"][0]
    assert top["pairwise"] == 45
    assert top["spanning"] == 9
    assert top["rule_decision"] == RESOLUTION_NAME_RULE_SAME_ENTITY
    assert report["groups"][1]["rule_decision"] is None
    # Totals cover every duplicate group, not just the listed page.
    assert report["total_pairwise"] == 45 + 6
    assert report["duplicate_groups"] == 2

    second_page = name_group_report(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ETYPE,
        limit=1,
        offset=1,
        rules=name_rules_for(contract),
    )
    assert second_page["offset"] == 1
    assert second_page["listed_groups"] == 1
    assert second_page["groups"][0]["display_name"] == "FBI"
    assert second_page["groups"][0]["cumulative_share"] == 1.0

    empty_page = name_group_report(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ETYPE,
        limit=1,
        offset=2,
        rules=name_rules_for(contract),
    )
    assert empty_page["offset"] == 2
    assert empty_page["listed_groups"] == 0
    assert empty_page["duplicate_groups"] == 2
    assert empty_page["total_pairwise"] == 45 + 6
    assert empty_page["groups"] == []


def test_alias_rule_merges_across_different_names(db_session: Session, project: Project) -> None:
    """The case a per-name rule cannot express, and the model got wrong.

    `CIA` and `Central Intelligence Agency` are different names, so two separate
    rules would leave two entities. The live model called this pair
    `specialization_left_to_right` at 0.993 -- confidently wrong. An alias rule
    is how a reader states it once.
    """

    _entities(db_session, project, "CIA", 3)
    _entities(db_session, project, "Central Intelligence Agency", 2)
    run = _run(db_session, project)
    contract, _applied = apply_name_rules(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ETYPE,
        changes=[
            {
                "name": "CIA",
                "decision": RESOLUTION_NAME_RULE_SAME_ENTITY,
                "aliases": ["Central Intelligence Agency"],
            }
        ],
    )
    db_session.flush()

    result = _name_rule_candidates_from_db(
        db_session,
        run=run,
        contract=contract,
        pair_actions={},
        persist_candidates=True,
    )

    # ONE group of five, so four links -- not two groups of three and two.
    assert result.stats["auto_merge"] == 4
    assert result.stats["rules_applied"] == 1


def test_alias_rule_absorbs_a_standalone_rule_on_the_same_name(
    db_session: Session, project: Project
) -> None:
    """A name must belong to one rule, or the lane builds overlapping stars."""

    _entities(db_session, project, "CIA", 2)
    _entities(db_session, project, "Central Intelligence Agency", 2)
    run = _run(db_session, project)
    _rule(db_session, project, "Central Intelligence Agency", RESOLUTION_NAME_RULE_SAME_ENTITY)
    contract, applied = apply_name_rules(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ETYPE,
        changes=[
            {
                "name": "CIA",
                "decision": RESOLUTION_NAME_RULE_SAME_ENTITY,
                "aliases": ["Central Intelligence Agency"],
            }
        ],
    )
    db_session.flush()

    assert len(applied) == 1
    assert applied[0]["normalized_name"] == "cia"
    assert applied[0]["aliases"] == ["central intelligence agency"]

    result = _name_rule_candidates_from_db(
        db_session,
        run=run,
        contract=contract,
        pair_actions={},
        persist_candidates=True,
    )
    assert result.stats["auto_merge"] == 3


def test_aliases_are_rejected_on_a_rejection(db_session: Session, project: Project) -> None:
    """`adjudicate` plus aliases would assert sameness and refuse it at once."""

    _entities(db_session, project, "Director", 2)
    _run(db_session, project)
    with pytest.raises(InvalidNameRuleError, match="only meaningful"):
        apply_name_rules(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=ETYPE,
            changes=[
                {
                    "name": "Director",
                    "decision": RESOLUTION_NAME_RULE_ADJUDICATE,
                    "aliases": ["Chief of Station"],
                }
            ],
        )


def test_alias_candidates_ignore_another_scopes_entities(
    db_session: Session, project: Project
) -> None:
    """A family proposed inside a branch must be built from that branch's names.

    Approving a family authors `same_entity` rules in the approving scope, so a
    family assembled from a different branch's entities rules names that do not
    exist where the rule lands.
    """

    other_branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="alias-scope-other",
        clock_at=utcnow(),
    )
    db_session.add(other_branch)
    db_session.flush()
    with selected_branch_scope(other_branch.id):
        _entities(db_session, project, "CIA", 3)
        _entities(db_session, project, "Central Intelligence Agency", 2)
        db_session.flush()
        # The branch that owns the names does see the family.
        assert [
            family["primary_normalized"]
            for family in alias_candidates(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name=ETYPE,
            ).families
        ] == ["central intelligence agency"]

    assert (
        alias_candidates(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=ETYPE,
        ).families
        == []
    )

    reading_branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="alias-scope-reader",
        clock_at=utcnow(),
    )
    db_session.add(reading_branch)
    db_session.flush()
    with selected_branch_scope(reading_branch.id):
        assert (
            alias_candidates(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name=ETYPE,
            ).families
            == []
        )


def test_alias_families_past_the_read_bound_are_reported_not_dropped(
    db_session: Session, project: Project
) -> None:
    """The bound is an input bound, and a reader is told when it binds.

    Families are assembled through hash maps, so the old 400-group cap bought
    no performance: it only decided how much alias recall was silently thrown
    away. Recall now runs to the bound, and a scan that stops short says so.
    """

    for index in range(6):
        _entities(db_session, project, f"Directorate Of Plans {index}", 2)
        _entities(db_session, project, f"DOP{index}", 2)
    db_session.flush()

    full = alias_candidates(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ETYPE,
    )
    # Every acronym family is found: none of them is beyond a cutoff now.
    assert len(full.families) == 6
    assert full.truncated is False
    assert full.scan_summary()["groups_truncated"] is False
    assert full.duplicate_groups == full.considered_groups == 12

    bounded = alias_candidates(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ETYPE,
        limit_groups=4,
    )
    assert bounded.truncated is True
    assert bounded.scan_summary() == {
        "duplicate_groups": 12,
        "considered_groups": 4,
        "groups_truncated": True,
        "families_found": len(bounded.families),
        "families_listed": len(bounded.families),
    }
