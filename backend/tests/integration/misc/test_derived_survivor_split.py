"""A survivor's values are derived, so splitting a member off takes them back.

Revision activation used to fold members' properties and aliases into the
survivor's stored row and never remove them. Now every activation recomputes
the survivors whose membership changed (``revision_derived_survivors``), and
the members a split releases return exactly what they had, with the
survivor's own values intact.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import ARCHIVE_REASON_MERGE, ARCHIVE_REASON_USER
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle import apply_asset_lifecycle
from backend.tests.support.guest_access import define_dimension, owner_role, restrict_entity
from backend.tests.support.survivor_scenarios import (
    Member,
    build_scenario,
    merge_all,
    new_entity,
    profile_of,
    reapply_from_scratch,
    split_off,
    stored_row,
)

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class Case:
    name: str
    survivor: Member
    members: list[Member]
    #: Index into ``members`` of the one split off.
    released: int
    #: What the survivor shows while every member is merged in.
    merged_properties: dict
    merged_aliases: set[str]
    #: What it shows once ``released`` is gone.
    split_properties: dict
    split_aliases: set[str]


_CASES = [
    Case(
        name="disjoint values",
        survivor=Member({"team": "Ops"}, ["Acme"]),
        members=[
            Member({"phone": "555-0100"}, ["Acme Corp"]),
            Member({"site": "North"}, ["Acme Inc"]),
        ],
        released=0,
        merged_properties={"team": "Ops", "phone": "555-0100", "site": "North"},
        merged_aliases={"Acme", "Acme Corp", "Acme Inc", "Member 1", "Member 2"},
        split_properties={"team": "Ops", "site": "North"},
        split_aliases={"Acme", "Acme Inc", "Member 2"},
    ),
    Case(
        name="survivor wins a shared key and keeps a shared alias",
        survivor=Member({"team": "Ops"}, ["Acme", "Shared"]),
        members=[Member({"team": "Other", "phone": "1"}, ["Shared"])],
        released=0,
        merged_properties={"team": "Ops", "phone": "1"},
        merged_aliases={"Acme", "Shared", "Member 1"},
        split_properties={"team": "Ops"},
        split_aliases={"Acme", "Shared"},
    ),
    Case(
        name="the next member by id fills a key the released member held",
        survivor=Member({}, []),
        members=[
            Member({"phone": "first"}, []),
            Member({"phone": "second", "site": "South"}, []),
        ],
        released=0,
        merged_properties={"phone": "first", "site": "South"},
        merged_aliases={"Member 1", "Member 2"},
        split_properties={"phone": "second", "site": "South"},
        split_aliases={"Member 2"},
    ),
    Case(
        name="a time series the member brought leaves with it",
        survivor=Member({"_tabular": {"time_series_properties": ["temp"], "kind": "own"}}, []),
        members=[
            Member({"_tabular": {"time_series_properties": ["temp", "load"]}}, []),
            Member({"_tabular": {"time_series_properties": ["flow"]}}, []),
        ],
        released=0,
        merged_properties={
            "_tabular": {"time_series_properties": ["temp", "load", "flow"], "kind": "own"}
        },
        merged_aliases={"Member 1", "Member 2"},
        split_properties={"_tabular": {"time_series_properties": ["temp", "flow"], "kind": "own"}},
        split_aliases={"Member 2"},
    ),
    Case(
        name="a survivor with no tabular block takes the member's whole block back out",
        survivor=Member({"team": "Ops"}, []),
        members=[Member({"_tabular": {"time_series_properties": ["temp"]}}, [])],
        released=0,
        merged_properties={"team": "Ops", "_tabular": {"time_series_properties": ["temp"]}},
        merged_aliases={"Member 1"},
        split_properties={"team": "Ops"},
        split_aliases=set(),
    ),
]


@pytest.mark.parametrize("case", _CASES, ids=[case.name for case in _CASES])
def test_split_returns_every_value_and_alias_to_its_entity(
    db_session: Session, project: Project, case: Case
) -> None:
    scenario = build_scenario(db_session, project, case.survivor, case.members)
    before_members = [stored_row(db_session, member) for member in scenario.members]

    merge_all(db_session, project, scenario.decisions)

    merged = stored_row(db_session, scenario.survivor)
    assert merged["properties"] == case.merged_properties
    assert merged["aliases"] == case.merged_aliases
    for member in scenario.members:
        assert stored_row(db_session, member)["archived"] is True

    split_off(db_session, project, scenario.decisions[case.released])

    split = stored_row(db_session, scenario.survivor)
    assert split["properties"] == case.split_properties
    assert split["aliases"] == case.split_aliases
    assert stored_row(db_session, scenario.members[case.released]) == before_members[case.released]
    for index, member in enumerate(scenario.members):
        if index != case.released:
            assert stored_row(db_session, member)["archived"] is True


def test_splitting_every_member_leaves_the_survivor_as_it_was(
    db_session: Session, project: Project
) -> None:
    scenario = build_scenario(
        db_session,
        project,
        Member({"team": "Ops", "empty": ""}, ["Acme", "ACME Ltd"]),
        [
            Member({"phone": "1", "team": "x"}, ["Acme Corp"]),
            Member({"site": "North"}, ["Acme Inc", "Shared"]),
            Member({"site": "South", "fax": "2"}, ["Shared"]),
        ],
    )
    before = stored_row(db_session, scenario.survivor)
    members_before = [stored_row(db_session, member) for member in scenario.members]

    merge_all(db_session, project, scenario.decisions)
    assert stored_row(db_session, scenario.survivor)["properties"] != before["properties"]
    for decision in scenario.decisions:
        split_off(db_session, project, decision)

    after = stored_row(db_session, scenario.survivor)
    assert after["properties"] == before["properties"]
    assert after["aliases"] == before["aliases"]
    assert after["provenance"] is None
    for member, was in zip(scenario.members, members_before, strict=True):
        assert stored_row(db_session, member) == was


def test_reapplying_a_revision_changes_nothing(db_session: Session, project: Project) -> None:
    scenario = build_scenario(
        db_session,
        project,
        Member({"team": "Ops"}, ["Acme"]),
        [Member({"phone": "1"}, ["Acme Corp"]), Member({"phone": "2", "site": "N"}, ["Acme Inc"])],
    )
    merge_all(db_session, project, scenario.decisions)
    once = stored_row(db_session, scenario.survivor)

    reapply_from_scratch(db_session, project)
    twice = stored_row(db_session, scenario.survivor)
    reapply_from_scratch(db_session, project)
    thrice = stored_row(db_session, scenario.survivor)

    assert once == twice == thrice
    assert once["properties"] == {"team": "Ops", "phone": "1", "site": "N"}


def test_the_order_merges_arrive_in_does_not_change_the_result(
    db_session: Session, project: Project
) -> None:
    members = [
        Member({"phone": "first", "a": "1"}, ["One"]),
        Member({"phone": "second", "b": "2"}, ["Two"]),
        Member({"phone": "third", "c": "3"}, ["Three"]),
    ]
    together = build_scenario(
        db_session, project, Member({"team": "Ops"}, ["Acme"]), members, base=1000
    )
    merge_all(db_session, project, together.decisions)

    # The same cluster, merged one member per activation and in reverse order.
    stepwise = build_scenario(
        db_session, project, Member({"team": "Ops"}, ["Acme"]), members, base=2000
    )
    for decision in reversed(stepwise.decisions):
        merge_all(db_session, project, [decision])

    left = stored_row(db_session, together.survivor)
    right = stored_row(db_session, stepwise.survivor)
    assert left["properties"] == right["properties"]
    assert left["aliases"] - {"Member 1", "Member 2", "Member 3"} == right["aliases"] - {
        "Member 1",
        "Member 2",
        "Member 3",
    }
    assert left["properties"]["phone"] == "first"


def test_an_entity_archived_on_purpose_stays_archived_after_a_split(
    db_session: Session, project: Project
) -> None:
    scenario = build_scenario(
        db_session,
        project,
        Member({"team": "Ops"}, []),
        [Member({"a": "1"}, []), Member({"b": "2"}, [])],
    )
    archived_by_person, retired_by_merge = scenario.members
    with owner_role(db_session):
        apply_asset_lifecycle(
            db_session,
            kind=AssetKind.ENTITY,
            asset_id=archived_by_person.id,
            project_id=project.id,
            action="archive",
            actor_id=None,
        )
    db_session.flush()
    assert stored_row(db_session, archived_by_person)["reason"] == ARCHIVE_REASON_USER

    merge_all(db_session, project, scenario.decisions)
    assert stored_row(db_session, archived_by_person)["reason"] == ARCHIVE_REASON_USER
    assert stored_row(db_session, retired_by_merge)["reason"] == ARCHIVE_REASON_MERGE

    for decision in scenario.decisions:
        split_off(db_session, project, decision)

    kept = stored_row(db_session, archived_by_person)
    assert kept["archived"] is True and kept["reason"] == ARCHIVE_REASON_USER
    restored = stored_row(db_session, retired_by_merge)
    assert restored["archived"] is False and restored["reason"] is None


def test_a_live_row_never_keeps_an_archive_reason(db_session: Session, project: Project) -> None:
    entity = new_entity(db_session, project, "Solo", number=3000)
    db_session.execute(
        text("UPDATE entities SET archived_at = now(), archived_reason = 'merge' WHERE id = :id"),
        {"id": entity.id},
    )
    db_session.execute(
        text("UPDATE entities SET archived_at = NULL WHERE id = :id"), {"id": entity.id}
    )
    assert stored_row(db_session, entity)["reason"] is None


def test_a_member_with_its_own_record_requirement_never_folds_or_unfolds(
    db_session: Session, project: Project
) -> None:
    scenario = build_scenario(
        db_session,
        project,
        Member({"team": "Ops"}, ["Acme"]),
        [
            Member({"secret": "restricted"}, ["Hidden"]),
            Member({"office": "North"}, ["Shared tuple"]),
            Member({"phone": "1"}, ["Open"]),
        ],
    )
    restricted, shared, _open = scenario.members
    keys = define_dimension(db_session, project, "derived_fold_access", ["staff"])
    other = define_dimension(db_session, project, "derived_fold_other", ["staff"])
    restrict_entity(db_session, other, restricted.id, "staff")
    restrict_entity(db_session, keys, scenario.survivor.id, "staff")
    restrict_entity(db_session, keys, shared.id, "staff")

    merge_all(db_session, project, scenario.decisions)

    merged = stored_row(db_session, scenario.survivor)
    assert "secret" not in merged["properties"] and "Hidden" not in merged["aliases"]
    assert merged["properties"]["office"] == "North" and "Shared tuple" in merged["aliases"]
    # The open member folds too: a member with no requirement of its own does.
    assert merged["properties"]["phone"] == "1"

    split_off(db_session, project, scenario.decisions[1])

    after = stored_row(db_session, scenario.survivor)
    assert "office" not in after["properties"] and "Shared tuple" not in after["aliases"]
    assert after["properties"]["phone"] == "1"
    assert "secret" not in after["properties"]


def test_a_value_the_survivor_was_given_since_the_merge_stays_after_a_split(
    db_session: Session, project: Project
) -> None:
    scenario = build_scenario(
        db_session,
        project,
        Member({"team": "Ops"}, []),
        [Member({"phone": "1", "site": "N"}, [])],
    )
    merge_all(db_session, project, scenario.decisions)
    db_session.execute(
        text(
            "UPDATE entities SET properties = jsonb_set(properties::jsonb, '{phone}', '\"own\"') "
            "WHERE id = :id"
        ),
        {"id": scenario.survivor.id},
    )

    split_off(db_session, project, scenario.decisions[0])

    after = stored_row(db_session, scenario.survivor)
    assert after["properties"] == {"team": "Ops", "phone": "own"}


def test_a_purged_members_values_stay_on_the_survivor(
    db_session: Session, project: Project
) -> None:
    scenario = build_scenario(
        db_session, project, Member({"team": "Ops"}, []), [Member({"phone": "1"}, ["Gone"])]
    )
    merge_all(db_session, project, scenario.decisions)
    before = stored_row(db_session, scenario.survivor)
    assert before["properties"]["phone"] == "1"
    # The member's row no longer exists, so nothing else holds its values.
    db_session.execute(
        text(
            "UPDATE entities SET fold_provenance = (SELECT jsonb_object_agg(key, "
            "jsonb_build_array(gen_random_uuid()::text, value ->> 1)) "
            "FROM jsonb_each(fold_provenance)) WHERE id = :id"
        ),
        {"id": scenario.survivor.id},
    )

    reapply_from_scratch(db_session, project)

    after = stored_row(db_session, scenario.survivor)
    assert after["properties"]["phone"] == "1" and "Gone" in after["aliases"]
    assert after["provenance"] is None


def test_only_survivors_whose_membership_changed_are_recomputed(
    db_session: Session, project: Project
) -> None:
    changed = build_scenario(
        db_session, project, Member({"team": "Ops"}, []), [Member({"a": "1"}, [])], base=1000
    )
    untouched = build_scenario(
        db_session, project, Member({"team": "Ops"}, []), [Member({"b": "2"}, [])], base=2000
    )
    merge_all(db_session, project, changed.decisions + untouched.decisions)
    marker = "2000-01-01T00:00:00+00"
    db_session.execute(
        text("UPDATE entities SET updated_at = CAST(:marker AS timestamptz) WHERE id = :id"),
        {"marker": marker, "id": untouched.survivor.id},
    )

    split_off(db_session, project, changed.decisions[0])

    stamp = db_session.execute(
        text("SELECT to_char(updated_at, 'YYYY') FROM entities WHERE id = :id"),
        {"id": untouched.survivor.id},
    ).scalar_one()
    assert stamp == "2000"
    assert stored_row(db_session, changed.survivor)["properties"] == {"team": "Ops"}


def test_splitting_a_member_takes_its_profile_edits_off_the_survivor(
    db_session: Session, project: Project
) -> None:
    scenario = build_scenario(
        db_session,
        project,
        Member({}, []),
        [Member({}, []), Member({}, [])],
    )
    keeper = scenario.survivor
    first, second = scenario.members
    for entity, overrides, actions in (
        (keeper, {"properties": {"role": "own"}}, {}),
        (
            first,
            {"properties": {"role": "first", "tier": "gold"}, "summary": "first summary"},
            {"properties": {"queue": "A"}, "provenance": {"queue": "run-1"}},
        ),
        (second, {"properties": {"tier": "silver", "region": "west"}}, {}),
    ):
        db_session.add(
            EntityProfile(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                display_name=entity.canonical_name,
                summary="",
                profile_properties={},
                claim_groups=[],
                conflicts=[],
                provenance_summary={},
                source_counts={},
                generated_fields={},
                user_overrides=overrides,
                action_writeback=actions,
                user_override_fields=[],
                source_fingerprint=f"fingerprint:{entity.id}",
            )
        )
    db_session.flush()

    merge_all(db_session, project, scenario.decisions)
    folded = profile_of(db_session, keeper)
    assert folded.user_overrides["properties"] == {
        "role": "own",
        "tier": "gold",
        "region": "west",
    }
    assert folded.user_overrides["summary"] == "first summary"
    assert folded.action_writeback["properties"] == {"queue": "A"}

    split_off(db_session, project, scenario.decisions[0])

    after = profile_of(db_session, keeper)
    # The survivor's own edit stays, the released member's edits leave, and
    # the remaining member's edit that lost the gap to the released one fills it.
    assert after.user_overrides == {
        "properties": {"role": "own", "tier": "silver", "region": "west"}
    }
    assert after.action_writeback == {}
    released = profile_of(db_session, first)
    assert released.user_overrides["properties"] == {"role": "first", "tier": "gold"}
    assert released.action_writeback["properties"] == {"queue": "A"}


def test_a_value_released_on_a_member_leaves_with_it(db_session: Session, project: Project) -> None:
    scenario = build_scenario(db_session, project, Member({"team": "Ops"}, []), [Member({}, [])])
    merge_all(db_session, project, scenario.decisions)
    member = scenario.members[0]
    # A value a rule withdrawal writes back to the member after the merge.
    db_session.execute(
        text('UPDATE entities SET properties = \'{"badge": "B-7"}\'::jsonb WHERE id = :id'),
        {"id": member.id},
    )
    with owner_role(db_session):
        db_session.execute(
            text(
                "SELECT lodge_private.fold_released_member_values("
                ":project, :member, ARRAY['badge'])"
            ),
            {"project": project.id, "member": member.id},
        )
    assert stored_row(db_session, scenario.survivor)["properties"]["badge"] == "B-7"

    split_off(db_session, project, scenario.decisions[0])

    assert stored_row(db_session, scenario.survivor)["properties"] == {"team": "Ops"}
    assert stored_row(db_session, member)["properties"] == {"badge": "B-7"}


def test_the_migration_backfills_the_reason_of_members_a_merge_archived(
    db_session: Session, project: Project
) -> None:
    scenario = build_scenario(db_session, project, Member({}, []), [Member({}, []), Member({}, [])])
    merge_all(db_session, project, scenario.decisions)
    unrelated = new_entity(db_session, project, "Archived elsewhere", number=9000)
    # Rows written before the column existed carry no reason.
    db_session.execute(
        text(
            "UPDATE entities SET archived_reason = NULL, "
            "archived_at = coalesce(archived_at, now()) WHERE id = ANY(:ids)"
        ),
        {"ids": [member.id for member in scenario.members] + [unrelated.id]},
    )

    migration = importlib.import_module("backend.migrations.versions.0803_derived_survivors")
    with owner_role(db_session):
        db_session.execute(text(migration._BACKFILL_MERGE_ARCHIVES))

    assert {stored_row(db_session, member)["reason"] for member in scenario.members} == {
        ARCHIVE_REASON_MERGE
    }
    assert stored_row(db_session, unrelated)["reason"] is None
