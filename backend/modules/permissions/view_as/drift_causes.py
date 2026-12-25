"""Why one persona's access to one record moved: what opens it, what they hold, what changed.

A record opens when the persona holds a key its requirement accepts. Access
therefore moves only when the requirement changes (a rule, or the links and
values a rule reads), or the persona's keys change (their grants, or the links
a grant rule follows). For each drifted record this finds the key that opened
it before and no longer does (lost), or that opens it now and did not
(gained), then the recorded change that moved that key: the record it stands
for removed or added, a link between that record and this one or the
persona's own record ended or made, directly or through the records a rule
follows, a grant removed or given. A record made since opens because it is new.
When no key explains it but the requirement changed, what the rules read just
before says why: a link, a value or a rule edit, else the change itself.

Only when none of that is found (``explain``) does ``guess`` name the change of
this record most likely to have moved it. Nothing found is said as such, with
where it looked.

Decisions here are pure: ``drift_evidence`` reads everything first.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import timedelta
from functools import cached_property
from typing import Any

from backend.modules.permissions.access_changes.language import Names, relation_phrase
from backend.modules.permissions.access_changes.model import Person
from backend.modules.permissions.data_access.field_paths import rule_field_reads
from backend.modules.permissions.data_access.rule_store import StoredRule, related_paths
from backend.modules.permissions.data_access.rules import ClassificationRule, GrantRule
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.modules.permissions.view_as.drift_evidence import Evidence, Found

# Audit events of an access rule edit, with how a sentence says each.
_RULE_EDITS = {"created": "Added", "updated": "Edited", "deleted": "Deleted"}
# Links carry the writer's clock, requirements the database's.
_CLOCKS = timedelta(minutes=1)


@dataclass(frozen=True)
class Subject:
    """The persona a record is explained for."""

    name: str
    person: Person
    # 'kind:id' of a real person whose grants are stored, else None.
    principal: str | None
    linked: frozenset[uuid.UUID]


@dataclass(frozen=True)
class Context:
    names: Names
    rules: dict[uuid.UUID, StoredRule]
    key_records: dict[uuid.UUID, uuid.UUID]
    found: Found
    record_names: dict[str, str]

    @cached_property
    def followed_types(self) -> set[str]:
        """The link types enabled rules follow."""
        return {
            step.relationship_type
            for path in related_paths(
                stored.rule for stored in self.rules.values() if stored.enabled
            )
            for step in path
        }


def acceptable(requirement: AccessRequirements | None) -> set[uuid.UUID]:
    if requirement is None:
        return set()
    return {key for scope in requirement.scopes for key in scope.acceptable_keys}


def _any(_item: Evidence) -> bool:
    return True


class _Explainer:
    def __init__(self, record_id: str, subject: Subject, ctx: Context) -> None:
        self.record = uuid.UUID(record_id)
        self.subject = subject
        self.ctx = ctx
        self.found = ctx.found

    def _ended(
        self, change: str, record: uuid.UUID, test: Callable[[Evidence], bool] = _any
    ) -> Evidence | None:
        touching = self.found.ended_by_record.get(record, [])
        return next((item for item in touching if item.change == change and test(item)), None)

    def _added(
        self, change: str, record: uuid.UUID, test: Callable[[Evidence], bool] = _any
    ) -> Evidence | None:
        touching = self.found.added_by_record.get(record, [])
        return max(
            (item for item in touching if item.change == change and test(item)),
            key=lambda item: item.at,
            default=None,
        )

    def _grant(self, change: str, key: uuid.UUID) -> Evidence | None:
        """The first removal, or the latest gift, of this key to the persona."""
        found = [
            item
            for item in self.found.grants_by_principal.get(self.subject.principal or "", [])
            if item.change == change and item.key_id == key
        ]
        if change == "grant_removed":
            return found[0] if found else None
        return max(found, key=lambda item: item.at, default=None)

    def requirement_change(self) -> Evidence | None:
        return self._ended("requirement_changed", self.record)

    def _held_by_persona(self, record: uuid.UUID) -> Callable[[Evidence], bool]:
        return lambda item: any(item.links(record, mine) for mine in self.subject.linked)

    def key_cause(
        self, key: uuid.UUID, ended: bool, requirement_moved: bool, holding_moved: bool
    ) -> Evidence | None:
        """The recorded change that made ``key`` stop (ended) or start opening the record.

        The record ``key`` stands for was removed or added; a link between it and
        this record moved (when the requirement moved); a link between it and
        the persona's own record moved, or the persona's grant of it moved
        (when the holding moved).
        """
        find = self._ended if ended else self._added
        record, link, grant = (
            ("record_archived", "link_removed", "grant_removed")
            if ended
            else ("record_added", "link_added", "grant_added")
        )
        other = self.ctx.key_records.get(key)
        candidates: list[Evidence | None] = []
        followed = self.found.followed
        if other is not None:
            candidates.append(find(record, other))
            if requirement_moved:
                candidates.append(find(link, other, lambda item: item.links(other, self.record)))
                if followed is not None:
                    candidates.append(followed.moved(self.record, other, ended))
            if holding_moved:
                candidates.append(find(link, other, self._held_by_persona(other)))
                if followed is not None:
                    candidates += [
                        followed.moved(mine, other, ended)
                        for mine in sorted(self.subject.linked, key=str)
                    ]
        if holding_moved and self.subject.principal:
            candidates.append(self._grant(grant, key))
        found = [item for item in candidates if item is not None]
        return next((item for item in found if not item.rewritten), found[0] if found else None)

    def made(self) -> Evidence | None:
        """This record's own creation: it did not exist when access was accepted."""
        return self._added("record_added", self.record)

    def behind_requirement(self, lost: bool) -> Evidence | None:
        """What the rules read that moved just before this record's requirement last changed.

        The latest of a link the rules follow, a value they read on the record
        or on one they reach from it, and a rule edit: the requirement did
        change, so one of these moved it. A link a sync may only have rewritten
        is named when there is nothing else.
        """
        until = _CLOCKS + max(
            item.at
            for item in self.found.ended_by_record[self.record]
            if item.change == "requirement_changed"
        )
        followed = self.found.followed
        if followed is not None:
            followed = followed.within(self.found.since, until)

        def link(certain: bool) -> Evidence | None:
            if followed is None:
                return None
            return followed.moved(self.record, None, lost, certain=certain) or followed.moved(
                self.record, None, not lost, certain=certain
            )

        moved = [item for item in _values_near(self.record, self.found) if item.at <= until]
        moved += [item for item in self.found.rule_edits if item.at <= until]
        surely = link(True)
        if surely is not None:
            moved.append(surely)
        return max(moved, key=lambda item: item.at, default=None) or link(False)

    def fallback(self) -> Evidence | None:
        """The recorded change of this record most likely to have moved it, else a rule edit.

        In order: a link the rules follow that ended or was made, a value a rule
        reads, any other link of the record, then a rule edit. A rule edit is
        project-wide, so it names this record's move only when nothing about the
        record itself does, and a link no rule follows cannot move access alone.
        """
        followed = self.ctx.followed_types

        def link(followed_only: bool) -> Evidence | None:
            def moved(item: Evidence) -> bool:
                return not followed_only or item.relationship_type in followed

            return self._ended("link_removed", self.record, moved) or self._added(
                "link_added", self.record, moved
            )

        value = max(
            self.found.values_by_record.get(self.record, []),
            key=lambda item: item.at,
            default=None,
        )
        edit = self.found.rule_edits[-1] if self.found.rule_edits else None
        return link(True) or value or link(False) or edit


def _near(record: uuid.UUID, found: Found) -> set[uuid.UUID]:
    """The record and every record the rules reach from it."""
    return found.followed.reached(record) if found.followed is not None else {record}


def _values_near(record: uuid.UUID, found: Found) -> list[Evidence]:
    """Values the rules read, written on the record or on one they reach from it."""
    return [item for near in _near(record, found) for item in found.values_by_record.get(near, [])]


def moved_by_data(
    record_id: str,
    cause: Evidence,
    keys: list[uuid.UUID],
    subject: Subject,
    ctx: Context,
    since_held: Context | None = None,
) -> bool:
    """Whether confirmed data the rules read moved this access, and nothing but data.

    Either a sheet made the record itself, or the cause is a record a key stands
    for or a link the rules follow, or a sheet changed a value the rules read
    and the record's requirement changed with it. A cause only guessed from the
    record's own history (no key, no requirement) does not count, nor a link a
    sync may only have rewritten, nor a requirement that changed for no reason
    found.

    Nothing does once a rule or who the persona stands for was edited, or the
    persona was given or lost a grant other than by the data linked to them:
    that may be what moved it. This is asked of all the time the record's access
    can have moved unseen, ``since_held``, not only of the part the cause is in.
    """
    found = (since_held or ctx).found
    if (
        found.rule_edits
        or any(str(item.source_id) == subject.person.principal_id for item in found.persona_edits)
        or any(
            not _follows_data(item, ctx)
            for item in found.grants_by_principal.get(subject.principal or "", [])
        )
    ):
        return False
    record = uuid.UUID(record_id)
    changed = any(
        item.change == "requirement_changed" for item in ctx.found.ended_by_record.get(record, [])
    )
    if cause.change in ("link_removed", "link_added"):
        return (
            (bool(keys) or changed)
            and not cause.rewritten
            and cause.relationship_type in ctx.followed_types
        )
    created = cause.change == "record_added" and cause.record_ids == (record,)
    if cause.change in ("record_archived", "record_added") and not created:
        return bool(keys) or changed
    if not created and not (cause.change == "value_changed" and changed):
        return False
    # A sheet's own write, with nothing written by hand that may have done it instead.
    return cause.mapping_id is not None and all(
        item.mapping_id is not None for item in _values_near(record, found)
    )


def _follows_data(grant: Evidence, ctx: Context) -> bool:
    """Whether a rule gives this grant from the records linked to the person."""
    stored = ctx.rules.get(grant.source_id) if grant.source_id else None
    return (
        stored is not None
        and isinstance(stored.rule, GrantRule)
        and stored.rule.selector.source == "linked_entity"
    )


def _former_holdings(
    explainer: _Explainer, requirement: AccessRequirements | None
) -> set[uuid.UUID]:
    """Keys of the old requirement the persona plausibly held: holds now, lost a grant
    for, or whose record ended or unlinked since."""
    subject = explainer.subject
    held = set(subject.person.keys)
    found = explainer.found
    removed = {
        item.key_id
        for item in found.grants_by_principal.get(subject.principal or "", [])
        if item.change == "grant_removed"
    }
    key_records = explainer.ctx.key_records

    def ended(key: uuid.UUID) -> bool:
        other = key_records.get(key)
        return other is not None and any(
            item.change in ("record_archived", "link_removed")
            for item in found.ended_by_record.get(other, [])
        )

    return {key for key in acceptable(requirement) if key in held or key in removed or ended(key)}


def _or_made(
    explainer: _Explainer, cause: Evidence | None, keys: list[uuid.UUID]
) -> tuple[Evidence | None, list[uuid.UUID]]:
    """This cause, unless the record is new and nothing certain happened to it since.

    Someone who opened every record of a kind never opened one made since, and
    a new record's first requirement and links are part of making it.
    """
    made = explainer.made()
    if made is None:
        return cause, keys
    later = (
        cause is not None
        and not cause.rewritten
        and cause.change != "requirement_changed"
        and cause.at > made.at + _CLOCKS
    )
    return (cause, keys) if later else (made, [])


def _behind(
    explainer: _Explainer,
    changed: Evidence | None,
    rewritten: tuple[Evidence | None, list[uuid.UUID]],
    moved: set[uuid.UUID],
    lost: bool,
) -> tuple[Evidence | None, list[uuid.UUID]]:
    """What changed the requirement, or the link that may only have been rewritten."""
    if changed is not None:
        behind = explainer.behind_requirement(lost)
        if behind is not None and not behind.rewritten:
            return behind, sorted(moved, key=str)
        if rewritten[0] is None:
            return behind or changed, sorted(moved, key=str)
    return rewritten


def explain_lost(
    record_id: str, subject: Subject, now: AccessRequirements | None, ctx: Context
) -> tuple[Evidence | None, list[uuid.UUID]]:
    """The change that made this record stop opening, and the keys it took away."""
    explainer = _Explainer(record_id, subject, ctx)
    changed = explainer.requirement_change()
    before = changed.before if changed is not None else now
    held_now = set(subject.person.keys)
    accepted_now = acceptable(now)
    rewritten: tuple[Evidence | None, list[uuid.UUID]] = (None, [])
    for key in sorted(_former_holdings(explainer, before), key=str):
        if key in accepted_now and key in held_now:
            continue
        cause = explainer.key_cause(key, True, key not in accepted_now, key not in held_now)
        if cause is not None and not cause.rewritten:
            return _or_made(explainer, cause, [key])
        if cause is not None and rewritten[0] is None:
            rewritten = cause, [key]
    if before == now:
        changed = None
    moved = acceptable(before) - accepted_now
    return _or_made(explainer, *_behind(explainer, changed, rewritten, moved, True))


def explain_gained(
    record_id: str, subject: Subject, now: AccessRequirements | None, ctx: Context
) -> tuple[Evidence | None, list[uuid.UUID]]:
    """The change that made this record open, and the keys it gave."""
    explainer = _Explainer(record_id, subject, ctx)
    changed = explainer.requirement_change()
    before = changed.before if changed is not None else now
    accepted_before = acceptable(before)
    rewritten: tuple[Evidence | None, list[uuid.UUID]] = (None, [])
    for key in sorted(acceptable(now) & set(subject.person.keys), key=str):
        cause = explainer.key_cause(key, False, key not in accepted_before, True)
        if cause is not None and not cause.rewritten:
            return _or_made(explainer, cause, [key])
        if cause is not None and rewritten[0] is None:
            rewritten = cause, [key]
    if before == now:
        changed = None
    moved = acceptable(now) - accepted_before
    cause, keys = _behind(explainer, changed, rewritten, moved, False)
    if cause is None:
        # Neither what opens it nor what they hold moved: it was held until its
        # sheet was confirmed.
        cause = next(
            (item for item in ctx.found.confirmed if explainer.record in item.record_ids), None
        )
    return _or_made(explainer, cause, keys)


def guess(
    record_id: str, subject: Subject, now: AccessRequirements | None, gained: bool, ctx: Context
) -> Evidence | None:
    """The recorded change most likely to have moved this record, when none surely did.

    An edit of the persona, then a link the rules follow from the record: one
    made to something the persona holds, or one that ended.
    """
    explainer = _Explainer(record_id, subject, ctx)
    edits = [
        item
        for item in ctx.found.persona_edits
        if str(item.source_id) == subject.person.principal_id
    ]
    if edits:
        return edits[-1]
    followed = ctx.found.followed
    if followed is not None:
        opening = {
            ctx.key_records[key]
            for key in acceptable(now) & set(subject.person.keys)
            if key in ctx.key_records
        }
        ends: list[uuid.UUID | None] = sorted(opening, key=str) if gained else [None]
        for end in ends:
            moved = followed.moved(explainer.record, end, not gained, certain=True)
            if moved is not None:
                return moved
    return explainer.fallback()


def flipped(
    subject: Subject,
    now: AccessRequirements | None,
    gained: bool,
    changes: Iterable[Evidence],
) -> Evidence | None:
    """The latest of these requirement changes after which this persona's access is as now.

    The record's requirement before it gave the persona the other answer, so it
    moved their access whenever a check came to see it.
    """
    grants = subject.person.grants()

    def opens(requirement: AccessRequirements | None) -> bool:
        return requirement is None or grants.permits(requirement)

    if opens(now) is not gained:
        return None
    return max(
        (item for item in changes if opens(item.before) is not gained),
        key=lambda item: item.at,
        default=None,
    )


def rule_fields(rules: Iterable[StoredRule]) -> set[str]:
    """Top-level fields enabled classification rules read from a record."""
    fields = {
        path[-1]
        for stored in rules
        if stored.enabled and isinstance(stored.rule, ClassificationRule)
        for path, _kinds in rule_field_reads(stored.rule)
        if path
    }
    fields.discard("entity_type")
    return fields


def describe(
    cause: Evidence,
    keys: list[uuid.UUID],
    record_id: str,
    subject: Subject,
    ctx: Context,
) -> dict[str, Any]:
    """The cause as one line, who or what made it, and what to open to see it."""
    found = ctx.found
    run = found.run_of(cause)
    by = _by(cause, run, found)
    record = ctx.record_names.get(record_id) or _named(found, uuid.UUID(record_id))
    text = _sentence(cause, keys, record, subject, ctx)
    source = (
        {
            "table_id": run.table_id,
            "table_name": run.table_name,
            "mapping_name": run.mapping_name,
            "run_id": run.run_id or None,
            "row_key": cause.row_key,
        }
        if run is not None
        else None
    )
    rule = None
    if cause.source_id is not None and (
        cause.change in _RULE_EDITS
        or cause.change in ("grant_removed", "grant_added", "input_confirmed")
    ):
        stored = ctx.rules.get(cause.source_id)
        rule = {"id": str(cause.source_id), "name": stored.name if stored else None}
    kind = (
        "rule_edited"
        if cause.change in _RULE_EDITS
        else "record_removed"
        if cause.change == "record_archived"
        else cause.change
    )
    anchor = run.run_id if run is not None and run.run_id else cause.at.isoformat()
    return {
        "id": _cause_id(cause),
        "kind": kind,
        "at": cause.at.isoformat(),
        "by": by,
        "text": text,
        "source": source,
        "rule": rule,
        "group": f"{kind}|{anchor}|{cause.mapping_id or cause.source_id or ''}",
    }


def _cause_id(cause: Evidence) -> str:
    """The same for one change wherever it shows: one link that moved two records."""
    parts = (
        cause.change,
        cause.at.isoformat(),
        ",".join(sorted(str(record) for record in cause.record_ids)),
        cause.relationship_type,
        cause.key_id or cause.dimension_id,
        cause.source_id,
        cause.row_key,
        cause.name,
    )
    return "|".join("" if part is None else str(part) for part in parts)


def _named(found: Found, record: uuid.UUID | None, *, kind: bool = True) -> str:
    if record is None:
        return "a record"
    name, type_name = found.records.get(record, (None, None))
    if name is None:
        return "a record that is no longer available"
    return f"{name} ({type_name})" if kind and type_name else name


def _by(cause: Evidence, run: Any, found: Found) -> str | None:
    """Who or what made the change, when Lodge knows."""
    if run is not None and cause.change != "input_confirmed":
        return f"Sync of {run.table_name}"
    if cause.change in _RULE_EDITS or cause.change == "persona_edited":
        return cause.name or found.actors.get(cause.actor or "")
    if cause.actor and cause.actor in found.actors:
        return found.actors[cause.actor]
    if cause.change in ("requirement_changed", "grant_removed", "grant_added"):
        return "Access rules"
    return None


def _sentence(
    cause: Evidence, keys: list[uuid.UUID], record: str, subject: Subject, ctx: Context
) -> str:
    found, names = ctx.found, ctx.names
    if cause.change == "record_archived":
        return f"Removed {_named(found, cause.record_ids[0])}"
    if cause.change == "persona_edited":
        return f"Edited the persona {subject.name}"
    if cause.change == "input_confirmed":
        run = found.run_of(cause)
        sheet = f"the sheet {run.table_name}" if run is not None else "the existing records"
        return f"Confirmed {sheet}, which released {record}"
    if cause.change == "record_added" and cause.record_ids[0] not in found.records:
        return f"Added {record}"
    if cause.change == "record_added":
        return f"Added {_named(found, cause.record_ids[0])}"
    if cause.change in ("link_removed", "link_added"):
        verb = relation_phrase(cause.relationship_type or "linked to")
        start = _named(found, cause.from_id, kind=False)
        link = f"{start} {verb} {_named(found, cause.to_id, kind=False)}"
        row = f" (row {cause.row_key})" if cause.row_key and len(cause.row_key) <= 24 else ""
        action = "Removed the link" if cause.change == "link_removed" else "Linked"
        return f"{action} {link}{row}"
    if cause.change == "grant_removed":
        return f"{subject.name} no longer holds {names.name(cause.key_id or cause.dimension_id)}"
    if cause.change == "grant_added":
        return f"{subject.name} was given {names.name(cause.key_id or cause.dimension_id)}"
    if cause.change == "requirement_changed":
        labels = ", ".join(names.name(key) for key in keys)
        if not labels:
            return f"What someone needs to open {record} was worked out again"
        return f"{record} changed what opens it: {labels}"
    if cause.change == "value_changed":
        return f"Updated {cause.name} on {record}"
    stored = ctx.rules.get(cause.source_id) if cause.source_id else None
    rule = f"the rule {stored.name}" if stored else "an access rule"
    return f"{_RULE_EDITS[cause.change]} {rule}"


__all__ = [
    "Context",
    "acceptable",
    "Subject",
    "describe",
    "explain_gained",
    "explain_lost",
    "flipped",
    "guess",
    "moved_by_data",
    "rule_fields",
]
