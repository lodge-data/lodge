"""Why a persona check's record moved: the explainer, without a database.

The model: a sheet row was deleted, the sync archived Corin Walden's athlete
record, and the manager lost the person
record that athlete record had opened.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from backend.modules.permissions.access_changes.language import Names
from backend.modules.permissions.access_changes.model import Person
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.permissions.view_as import drift_causes
from backend.modules.permissions.view_as.drift_evidence import (
    Evidence,
    Found,
    SourceRun,
    net_grants,
)

SINCE = datetime(2025, 3, 1, 20, 0, tzinfo=UTC)
AT = datetime(2025, 3, 2, 4, 5, 6, tzinfo=UTC)

ATHLETES = uuid.uuid4()  # the "athlete record" dimension
EVERYONE_DIM = uuid.uuid4()
CORIN_KEY = uuid.uuid4()  # the key standing for Corin's athlete record
EVERYONE = uuid.uuid4()
CORIN_ATHLETE = uuid.uuid4()
CORIN_PERSON = uuid.uuid4()
ADRIAN = uuid.uuid4()  # the manager's own linked record
MAPPING = uuid.uuid4()
RUN = "a0000002-0000-0000-0000-000000000000"
PRINCIPAL = "user:adrian"


def _names() -> Names:
    return Names(
        vocabulary={
            ATHLETES: "Athlete record",
            EVERYONE_DIM: "Everyone",
            CORIN_KEY: "Corin Walden (athlete record)",
            EVERYONE: "Everyone",
        },
        types={},
        roles={},
        groups={},
        people={PRINCIPAL: "Adrian"},
        key_dimensions={CORIN_KEY: ATHLETES, EVERYONE: EVERYONE_DIM},
    )


def _needs(*keys: tuple[uuid.UUID, uuid.UUID]) -> AccessRequirements:
    return AccessRequirements(
        scopes=frozenset(
            ScopeRequirement(dimension_id=dimension, acceptable_keys=frozenset([key]))
            for dimension, key in keys
        )
    )


def _adrian(*keys: uuid.UUID) -> drift_causes.Subject:
    person = Person(
        kind="user",
        principal_id="adrian",
        name="Adrian",
        keys={key: "because Adrian manages this athlete record" for key in keys},
    )
    return drift_causes.Subject(
        name="Adrian", person=person, principal=PRINCIPAL, linked=frozenset([ADRIAN])
    )


def _context(
    ended: list[Evidence] | None = None,
    added: list[Evidence] | None = None,
    rule_edits: list[Evidence] | None = None,
) -> drift_causes.Context:
    found = Found(
        since=SINCE,
        ended=ended or [],
        added=added or [],
        rule_edits=rule_edits or [],
        records={
            CORIN_ATHLETE: ("Corin Walden", "athlete record"),
            CORIN_PERSON: ("Corin Walden", "person"),
            ADRIAN: ("Adrian", "manager"),
        },
        runs={
            (str(MAPPING), AT.isoformat()): SourceRun(
                run_id=RUN,
                table_id="a0000001",
                table_name="Acme athletes - master",
                mapping_name="Athlete record (Acme athletes - master)",
            )
        },
    )
    return drift_causes.Context(
        names=_names(),
        rules={},
        key_records={CORIN_KEY: CORIN_ATHLETE},
        found=found,
        record_names={str(CORIN_PERSON): "Corin Walden (person)"},
    )


def _explain_lost(
    subject: drift_causes.Subject, now: AccessRequirements, ctx: drift_causes.Context
) -> dict | None:
    cause, keys = drift_causes.explain_lost(str(CORIN_PERSON), subject, now, ctx)
    if cause is None:
        return None
    return drift_causes.describe(cause, keys, str(CORIN_PERSON), subject, ctx)


def test_a_sync_that_archives_the_athlete_record_is_why_the_manager_lost_the_person():
    archived = Evidence(
        change="record_archived",
        at=AT,
        record_ids=(CORIN_ATHLETE,),
        mapping_id=MAPPING,
        row_key="9",
    )
    moved = Evidence(
        change="requirement_changed",
        at=AT,
        record_ids=(CORIN_PERSON,),
        before=_needs((ATHLETES, CORIN_KEY)),
    )
    ctx = _context(ended=[archived, moved])

    described = _explain_lost(_adrian(), _needs((EVERYONE_DIM, EVERYONE)), ctx)

    assert described is not None
    assert described["kind"] == "record_removed"
    assert described["by"] == "Sync of Acme athletes - master"
    assert described["text"] == "Removed Corin Walden (athlete record)"
    assert described["source"]["run_id"] == RUN
    assert described["group"] == f"record_removed|{RUN}|{MAPPING}"


def test_a_removed_link_to_the_managers_own_record_is_why_the_key_went():
    unlinked = Evidence(
        change="link_removed",
        at=AT,
        record_ids=(ADRIAN, CORIN_ATHLETE),
        relationship_type="manages",
        from_id=ADRIAN,
        to_id=CORIN_ATHLETE,
        mapping_id=MAPPING,
        row_key="42",
    )

    described = _explain_lost(_adrian(), _needs((ATHLETES, CORIN_KEY)), _context(ended=[unlinked]))

    assert described is not None
    assert described["kind"] == "link_removed"
    assert described["text"] == "Removed the link Adrian manages Corin Walden (row 42)"
    assert described["source"]["row_key"] == "42"


def test_a_long_row_key_is_kept_out_of_the_sentence_but_in_the_source():
    row = "b2f9cfe2a1d4c0e7b2f9cfe2a1d4c0e7"
    unlinked = Evidence(
        change="link_removed",
        at=AT,
        record_ids=(ADRIAN, CORIN_ATHLETE),
        relationship_type="manages",
        from_id=ADRIAN,
        to_id=CORIN_ATHLETE,
        mapping_id=MAPPING,
        row_key=row,
    )

    described = _explain_lost(_adrian(), _needs((ATHLETES, CORIN_KEY)), _context(ended=[unlinked]))

    assert described is not None
    assert described["text"] == "Removed the link Adrian manages Corin Walden"
    assert described["source"]["row_key"] == row


def test_a_removed_grant_is_named_when_no_record_or_link_moved():
    removed = Evidence(
        change="grant_removed",
        at=AT,
        principal=PRINCIPAL,
        key_id=CORIN_KEY,
        dimension_id=None,
        granted_at=SINCE - timedelta(days=30),
    )

    described = _explain_lost(_adrian(), _needs((ATHLETES, CORIN_KEY)), _context(ended=[removed]))

    assert described is not None
    assert described["kind"] == "grant_removed"
    assert described["text"] == "Adrian no longer holds Corin Walden (athlete record)"
    assert described["by"] == "Access rules"
    assert described["source"] is None


def test_nothing_recorded_gives_no_cause_rather_than_unrelated_history():
    cause, keys = drift_causes.explain_lost(
        str(CORIN_PERSON), _adrian(), _needs((ATHLETES, CORIN_KEY)), _context()
    )

    assert cause is None
    assert keys == []


def test_a_rule_edit_explains_a_move_no_key_accounts_for():
    rule = uuid.uuid4()
    edit = Evidence(change="updated", at=AT, source_id=rule, actor="mark", name="Mark")

    # Access moved, so its requirement is recorded as replaced just after the edit.
    moved = Evidence(
        change="requirement_changed",
        at=AT + timedelta(seconds=1),
        record_ids=(CORIN_PERSON,),
        before=_needs((EVERYONE_DIM, EVERYONE)),
    )

    described = _explain_lost(
        _adrian(CORIN_KEY),
        _needs((ATHLETES, CORIN_KEY)),
        _context(ended=[moved], rule_edits=[edit]),
    )

    assert described is not None
    assert described["kind"] == "rule_edited"
    assert described["by"] == "Mark"
    assert described["text"] == "Edited an access rule"
    assert described["rule"] == {"id": str(rule), "name": None}


def test_a_new_link_is_why_the_manager_gained_the_record():
    linked = Evidence(
        change="link_added",
        at=AT,
        record_ids=(ADRIAN, CORIN_ATHLETE),
        relationship_type="manages",
        from_id=ADRIAN,
        to_id=CORIN_ATHLETE,
    )
    ctx = _context(added=[linked])
    subject = _adrian(CORIN_KEY)

    cause, keys = drift_causes.explain_gained(
        str(CORIN_PERSON), subject, _needs((ATHLETES, CORIN_KEY)), ctx
    )

    assert cause is linked
    assert keys == [CORIN_KEY]
    described = drift_causes.describe(cause, keys, str(CORIN_PERSON), subject, ctx)
    assert described["text"] == "Linked Adrian manages Corin Walden"


def _grant(change: str, at: datetime, granted_at: datetime | None = None) -> Evidence:
    return Evidence(
        change=change, at=at, principal=PRINCIPAL, key_id=CORIN_KEY, granted_at=granted_at
    )


def test_a_withdraw_and_regrant_from_a_role_change_nets_to_nothing():
    removed = _grant("grant_removed", AT, granted_at=SINCE - timedelta(days=3))
    regranted = _grant("grant_added", AT + timedelta(seconds=2))

    ended, added = net_grants([removed], [regranted], SINCE)

    assert ended == []
    assert added == []


def test_a_grant_first_given_in_the_window_stays_new_from_when_it_was_first_given():
    first = SINCE + timedelta(hours=1)
    removed = _grant("grant_removed", AT, granted_at=first)
    regranted = _grant("grant_added", AT + timedelta(seconds=2))

    ended, added = net_grants([removed], [regranted], SINCE)

    assert ended == []
    assert [item.at for item in added] == [first]


def test_a_grant_that_stays_removed_is_kept():
    removed = _grant("grant_removed", AT, granted_at=SINCE - timedelta(days=3))

    ended, added = net_grants([removed], [], SINCE)

    assert ended == [removed]
    assert added == []
