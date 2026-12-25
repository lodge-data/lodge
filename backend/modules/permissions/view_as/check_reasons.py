"""Why a persona check lists a record: what lets the persona open it, or no longer.

A drifted record alone says nothing an administrator can act on. Each one is
explained the way the "who sees what" view explains a person's access, from
the grants the persona holds and the requirement on the record:

* a real person or guest is explained from the grants applied to them;
* a hypothetical persona, or a guest who has not signed in yet, from the
  grants the project's rules would give the facts it is checked with.

The reason never contradicts what the check found: when the grants and the
database disagree, the record is said to be still updating.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.view_as import AccessPersona
from backend.modules.permissions.access_changes.language import Names, relation_phrase
from backend.modules.permissions.access_changes.live import access_reason
from backend.modules.permissions.access_changes.model import AccessModel, Person
from backend.modules.permissions.access_changes.simulate import hold_grant
from backend.modules.permissions.data_access.grants import desired_grants
from backend.modules.permissions.data_access.rule_store import StoredRule, related_paths
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.modules.permissions.view_as import (
    drift_causes,
    drift_evidence,
    drift_holdings,
    drift_paths,
    drift_sources,
)
from backend.modules.permissions.view_as.holds import start_of
from backend.modules.permissions.view_as.subjects import Subject
from backend.modules.permissions.view_as.visibility import GrantRules, subject_facts

OUT_OF_PROJECT = "they can no longer open this project"
Grant = tuple[uuid.UUID | None, uuid.UUID | None, uuid.UUID | None]


def _applied(
    session: Session, project_id: uuid.UUID, refs: set[tuple[str, str]]
) -> dict[str, list[Grant]]:
    """The grants applied to these principals only: (key, dimension, granting rule)."""
    found: dict[str, list[Grant]] = defaultdict(list)
    if not refs:
        return found
    for kind, principal, key, dimension, source_id in session.execute(
        text(
            "SELECT principal_kind, principal_id, key_id, dimension_id, source_id "
            "FROM access_principal_grants WHERE project_id = :p "
            "AND (principal_kind, principal_id) IN "
            "(SELECT * FROM unnest(CAST(:kinds AS text[]), CAST(:ids AS text[])))"
        ),
        {
            "p": project_id,
            "kinds": [kind for kind, _ in sorted(refs)],
            "ids": [principal for _, principal in sorted(refs)],
        },
    ).all():
        found[f"{kind}:{principal}"].append((key, dimension, source_id))
    return found


def _people(
    session: Session,
    project_id: uuid.UUID,
    rules: GrantRules,
    stored: list[StoredRule],
    names: Names,
    rows: list[AccessPersona],
) -> dict[str, Person]:
    """Each of these personas as a person holding its grants, with why it holds each."""
    by_rule = {rule.id: rule for rule in stored}
    subjects = {str(row.id): (row, Subject.of(row)) for row in rows}
    facts = {
        pid: subject_facts(session, project_id, subject, pid)
        for pid, (_, subject) in subjects.items()
    }
    applied = _applied(
        session,
        project_id,
        {
            (subject.kind, str(subject.subject_id))
            for pid, (_, subject) in subjects.items()
            if facts[pid] is None
        },
    )
    people: dict[str, Person] = {}
    for pid, (row, subject) in subjects.items():
        person = Person(kind=subject.kind, principal_id=pid, name=row.name)
        known = facts[pid]
        if known is None:
            for key, dimension, source_id in applied.get(
                f"{subject.kind}:{subject.subject_id}", []
            ):
                rule = by_rule.get(source_id) if source_id else None
                hold_grant(person, rule, names, key, dimension)
        else:
            desired = desired_grants(session, project_id, known, rules.rules, rules.resolver)
            for (_, rule_id), (keys, dimensions) in desired.items():
                for key in keys:
                    hold_grant(person, by_rule.get(rule_id), names, key, None)
                for dimension in dimensions:
                    hold_grant(person, by_rule.get(rule_id), names, None, dimension)
        people[pid] = person
    return people


def drift_reasons(
    session: Session,
    project_id: uuid.UUID,
    model: AccessModel,
    held: set[str],
    rules: GrantRules,
    stored: list[StoredRule],
    names: Names,
    personas: list[AccessPersona],
    reach: dict[str, bool],
    drifted: list[dict[str, Any]],
    accepted: dict[str, Any],
    record_names: dict[str, str],
) -> None:
    """Add to each drifted item why the persona now opens, or no longer opens, each record,
    and the change that moved it (see ``explain_drift``)."""
    if not drifted:
        return
    wanted = {item["persona_id"] for item in drifted}
    people = _people(
        session,
        project_id,
        rules,
        stored,
        names,
        [row for row in personas if str(row.id) in wanted],
    )
    for person in people.values():
        model.people[person.ref] = person
    for item in drifted:
        pid = item["persona_id"]
        ref = people[pid].ref
        reasons = {rid: access_reason(model, ref, rid, True, held) for rid in item["gained"]}
        for rid in item["lost"]:
            reasons[rid] = (
                access_reason(model, ref, rid, False, held) if reach[pid] else OUT_OF_PROJECT
            )
        item["reasons"] = reasons
    rows = {str(row.id): row for row in personas}
    explain_drift(
        session, project_id, model, names, stored, rows, people, accepted, drifted, record_names
    )


def _requirement(model: AccessModel, rid: str) -> AccessRequirements | None:
    entry = model.records.get(rid)
    if entry is None or entry[2] is None:
        return None
    return model.requirements[entry[2]]


Windows = dict[tuple[int, str], list[datetime]]


def _windows(accepted: dict[str, Any], items: list[dict[str, Any]]) -> Windows:
    """For each record of each item, from when to look for what moved it, the likeliest first.

    Since the snapshot it is compared with, then, for a record that was held
    then, since before it was (see ``holds.held_from``).
    """
    found: Windows = {}
    for item in items:
        snapshot = accepted[item["persona_id"]][item["group"]]
        for rid in (*item["gained"], *item["lost"]):
            moments = {snapshot["as_of"], start_of(snapshot, rid)}
            found[id(item), rid] = sorted(
                (datetime.fromisoformat(value) for value in moments), reverse=True
            )
    return found


def explain_drift(
    session: Session,
    project_id: uuid.UUID,
    model: AccessModel,
    names: Names,
    stored: list[StoredRule],
    personas: dict[str, AccessPersona],
    people: dict[str, Person],
    accepted: dict[str, Any],
    drifted: list[dict[str, Any]],
    record_names: dict[str, str],
) -> None:
    """Add ``explanations`` to each drifted item: per record, what opens it now, what the
    persona holds, and the recorded change that moved it since what was accepted.

    A record nothing in that time explains is looked up once more from before
    it: a check can come to see a change long after it was made.
    """
    items = [item for item in drifted if item.get("group") in accepted.get(item["persona_id"], {})]
    if not items:
        return
    subjects: dict[str, Subject] = {pid: Subject.of(personas[pid]) for pid in people}
    # 'kind:id' of each persona that is a real person with stored grants, else None.
    principals = {
        pid: f"{subject.kind}:{subject.subject_id}"
        if not subject.hypothetical and subject.subject_id
        else None
        for pid, subject in subjects.items()
    }
    linked = drift_evidence.linked_entities(
        session,
        project_id,
        {principals[pid] or pid: set(subject.entity_ids) for pid, subject in subjects.items()},
        {principal for principal in principals.values() if principal},
    )
    explained = {
        pid: drift_causes.Subject(
            name=person.name,
            person=person,
            principal=principals[pid],
            linked=frozenset(linked.get(principals[pid] or pid, set())),
        )
        for pid, person in people.items()
    }
    history = _History(session, project_id, model, names, stored, explained, record_names)
    windows = _windows(accepted, items)
    records = {rid for item in items for rid in (*item["gained"], *item["lost"])}
    context, wording = history.read(records, min(min(found) for found in windows.values()))
    narrowed = {
        since: _within(context, since)
        for since in {at for found in windows.values() for at in found}
    }
    missing: list[tuple[dict[str, Any], str]] = []
    for item in items:
        subject = explained[item["persona_id"]]
        item["explanations"] = {}
        for rid in (*item["gained"], *item["lost"]):
            contexts = [narrowed[since] for since in windows[id(item), rid]]
            now = _requirement(model, rid)
            cause = _cause(rid, rid in item["gained"], subject, now, contexts)
            if cause is None:
                missing.append((item, rid))
            item["explanations"][rid] = {
                "requires": drift_holdings.requires(now, wording),
                "holds": drift_holdings.holds(subject.person, now, wording),
                "cause": None,
                "moved_by_data": False,
                **(cause or {}),
                "checked_since": contexts[0].found.since.isoformat(),
                "recorded_from": (
                    context.found.recorded_from.isoformat()
                    if contexts[0].found.unrecorded and context.found.recorded_from
                    else None
                ),
            }
    _explain_from_before(history, missing, explained, windows, narrowed)


def _within(
    context: drift_causes.Context, since: datetime, until: datetime | None = None
) -> drift_causes.Context:
    return replace(context, found=context.found.after(since, until))


_ONLY_WHEN = frozenset({"requirement_changed", "input_confirmed"})


def _cause(
    rid: str,
    gained: bool,
    subject: drift_causes.Subject,
    now: AccessRequirements | None,
    contexts: list[drift_causes.Context],
) -> dict[str, Any] | None:
    """The change that surely moved this record, from the first window that holds one.

    A requirement that changed without anything to say why, or a confirmation
    that ended a hold, says when access moved but not what changed, so a wider
    window is asked for that first. That the record itself was made before the
    first window is only named when nothing in it is found.
    """
    explain = drift_causes.explain_gained if gained else drift_causes.explain_lost
    found = None
    for context in contexts:
        cause, keys = explain(rid, subject, now, context)
        if cause is None or (
            found is not None
            and (
                cause.change in _ONLY_WHEN
                or cause.record_ids == (uuid.UUID(rid),)
                and cause.change == "record_added"
            )
        ):
            continue
        found = {
            "cause": drift_causes.describe(cause, keys, rid, subject, context),
            "moved_by_data": drift_causes.moved_by_data(
                rid, cause, keys, subject, context, contexts[-1]
            ),
        }
        if cause.change not in _ONLY_WHEN:
            break
    return found


# How long before a record's requirement changed to look for what changed it.
_BEFORE_CHANGE = timedelta(days=1)
_AFTER_CHANGE = timedelta(minutes=1)


def _explain_from_before(
    history: _History,
    missing: list[tuple[dict[str, Any], str]],
    subjects: dict[str, drift_causes.Subject],
    windows: Windows,
    narrowed: dict[datetime, drift_causes.Context],
) -> None:
    """Explain what no window did: a change made before them, else the likeliest guess.

    An earlier change counts only when the record's requirement before it gave
    this persona the other answer. Neither is ever accepted without a person.
    """
    if not missing:
        return
    changes = history.requirement_changes({rid for _, rid in missing})
    flips: dict[tuple[int, str], drift_evidence.Evidence] = {}
    for item, rid in missing:
        flip = drift_causes.flipped(
            subjects[item["persona_id"]],
            _requirement(history.model, rid),
            rid in item["gained"],
            changes.get(rid, []),
        )
        if flip is not None:
            flips[id(item), rid] = flip
    earlier = None
    if flips:
        since = min(flip.at for flip in flips.values()) - _BEFORE_CHANGE
        earlier, _ = history.read({rid for _, rid in flips}, since)
    for item, rid in missing:
        subject = subjects[item["persona_id"]]
        flip = flips.get((id(item), rid))
        cause = None
        if flip is not None and earlier is not None:
            around = _within(earlier, flip.at - _BEFORE_CHANGE, flip.at + _AFTER_CHANGE)
            now = _requirement(history.model, rid)
            cause = _cause(rid, rid in item["gained"], subject, now, [around])
        if cause is None:
            for since in windows[id(item), rid]:
                within = narrowed[since]
                now = _requirement(history.model, rid)
                guess = drift_causes.guess(rid, subject, now, rid in item["gained"], within)
                if guess is not None:
                    cause = {"cause": drift_causes.describe(guess, [], rid, subject, within)}
                    break
        if cause is not None:
            item["explanations"][rid]["cause"] = cause["cause"]


class _History:
    """Reads what changed around some records and personas, from any moment on."""

    def __init__(
        self,
        session: Session,
        project_id: uuid.UUID,
        model: AccessModel,
        names: Names,
        stored: list[StoredRule],
        subjects: dict[str, drift_causes.Subject],
        record_names: dict[str, str],
    ) -> None:
        self.session = session
        self.project_id = project_id
        self.model = model
        self.names = names
        self.stored = stored
        self.subjects = subjects
        self.record_names = record_names
        self.real = {subject.principal for subject in subjects.values() if subject.principal}
        self.own = {record for subject in subjects.values() for record in subject.linked}

    def requirement_changes(self, records: set[str]) -> dict[str, list[drift_evidence.Evidence]]:
        """Every recorded requirement change of these records, however long ago."""
        found: dict[str, list[drift_evidence.Evidence]] = defaultdict(list)
        started = drift_evidence.recording_started(self.session)
        if started is None:
            return found
        ids = {uuid.UUID(rid) for rid in records}
        for item in drift_evidence.ended_inputs(
            self.session, self.project_id, started, ids, (), change="requirement_changed"
        ):
            found[str(item.record_ids[0])].append(item)
        return found

    def read(
        self, records: set[str], since: datetime
    ) -> tuple[drift_causes.Context, drift_holdings.Wording]:
        """Everything recorded after ``since`` that can have moved these records.

        Evidence is read twice: once for the records, the records their
        requirements name and the personas' own records, then for the records
        named by any requirement those records had before, which the first read
        reveals.
        """
        session, project_id = self.session, self.project_id
        ids = {uuid.UUID(rid) for rid in records}
        keys = {
            key for rid in records for key in drift_causes.acceptable(_requirement(self.model, rid))
        } | {key for subject in self.subjects.values() for key in subject.person.keys}
        key_records, key_values = drift_evidence.key_records(session, project_id, keys)
        asked = ids | set(key_records.values()) | self.own
        ended = drift_evidence.ended_inputs(session, project_id, since, asked, self.real)
        earlier = {
            key
            for item in ended
            if item.change == "requirement_changed"
            for key in drift_causes.acceptable(item.before)
        } - keys
        if earlier:
            more, more_values = drift_evidence.key_records(session, project_id, earlier)
            key_records.update(more)
            key_values.update(more_values)
            extra = set(more.values()) - asked
            asked |= extra
            ended += drift_evidence.ended_inputs(session, project_id, since, extra, ())
        followed = drift_paths.follow(
            session,
            project_id,
            related_paths(rule.rule for rule in self.stored if rule.enabled),
            ids | self.own,
            since,
        )
        kinds: dict[str, set[uuid.UUID]] = defaultdict(set)
        for rid in records & set(self.model.records):
            kinds[self.model.groups[self.model.records[rid][1]].asset_kind].add(uuid.UUID(rid))
        found = drift_evidence.Found(
            since=since,
            recorded_from=drift_evidence.recording_started(session),
            ended=sorted(ended, key=lambda item: item.at),
            added=[
                *drift_evidence.current_links(session, project_id, asked),
                *drift_evidence.records_made(
                    session, project_id, set(key_records.values()) - ids, since
                ),
                *drift_evidence.new_records(session, project_id, kinds, since),
                *drift_evidence.grants_made(session, project_id, self.real, since),
            ],
            rule_edits=drift_evidence.rule_edits(session, project_id, since),
            values=drift_evidence.values_written(
                session,
                project_id,
                {near for record in ids for near in followed.reached(record)},
                drift_causes.rule_fields(self.stored),
                since,
            ),
            persona_edits=drift_evidence.persona_edits(session, project_id, since),
            confirmed=drift_evidence.inputs_confirmed(session, project_id, ids, since),
            followed=followed,
        )
        drift_sources.describe_sources(session, project_id, found, key_records.values())
        context = drift_causes.Context(
            names=self.names,
            rules={rule.id: rule for rule in self.stored},
            key_records=key_records,
            found=found,
            record_names=self.record_names,
        )
        wording = drift_holdings.Wording(
            names=self.names,
            rules=tuple(self.stored),
            verbs=drift_holdings.grant_verbs(self.stored, self.names),
            key_records=key_records,
            key_values=key_values,
            record_names={record: name for record, (name, _kind) in found.records.items()},
        )
        return context, wording


def relationship_names(session: Session, project_id: uuid.UUID, ids: set[str]) -> dict[str, str]:
    """'Coach T manages Athlete 2' for each of these relationships, which have no name."""
    if not ids:
        return {}
    rows = session.execute(
        text(
            "SELECT r.id::text, coalesce(a.canonical_name, 'a record'), r.relationship_type, "
            "coalesce(b.canonical_name, 'a record') FROM entity_relationships r "
            # Only this project's records are named: a link may reach another project.
            "LEFT JOIN entities a ON a.id = r.from_entity_id AND a.project_id = r.project_id "
            "LEFT JOIN entities b ON b.id = r.to_entity_id AND b.project_id = r.project_id "
            "WHERE r.project_id = :p AND r.id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"p": project_id, "ids": sorted(ids)},
    ).all()
    return {rid: f"{source} {relation_phrase(kind)} {target}" for rid, source, kind, target in rows}


__all__ = ["OUT_OF_PROJECT", "drift_reasons", "relationship_names"]
