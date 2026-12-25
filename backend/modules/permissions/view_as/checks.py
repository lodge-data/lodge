"""Persona checks: every persona held to its expectations and to what was accepted.

Correct rules are not enough on their own: what people open also depends on
how data is marked and linked, and on the code that applies the rules. So each
saved persona is checked continuously. The governance worker computes what
every persona opens, from the same rows and grants the database enforces (see
``compare.persona_reads``), and compares it with:

* the persona's expectations (``expectations``), which are always enforced;
* what was accepted for it last. A change since then is drift. Drift in a kind
  of record an access change touched, approved by a person after the accepted
  snapshot, is explained: it becomes the new accepted snapshot and is listed as
  explained. So is ordinary movement in the data the rules read, once a later
  check still finds it (see ``routine_drift``). Any other drift waits for an
  administrator to accept it.

A check runs when access work for the project finishes and every rule has been
applied, after a deploy, once a day, when expectations change, and on request.
A problem found for the first time is confirmed by a check minutes later
before it fails the check (see ``check_confirm``), so a check that lands
while access is still being written does not report it. A failing check
notifies the project's access checkers once per distinct problem.
"""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ops.audit_log import record_event
from backend.models.access.view_as import AccessCheckState, AccessPersona
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.access_changes.language import Names, load_names, plural
from backend.modules.permissions.access_changes.live import (
    _applying,
    classified_groups,
    database_visible,
)
from backend.modules.permissions.access_changes.model import AccessModel, Group
from backend.modules.permissions.access_changes.simulate import Scope, build_records
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.governance_rules import Progress
from backend.modules.permissions.data_access.record_source import _has_column, table_of
from backend.modules.permissions.data_access.rule_store import list_rules
from backend.modules.permissions.data_access.work import WorkItem
from backend.modules.permissions.view_as.check_confirm import CONFIRM_AFTER, confirm
from backend.modules.permissions.view_as.check_reasons import drift_reasons, relationship_names
from backend.modules.permissions.view_as.compare import persona_reads
from backend.modules.permissions.view_as.expectations import (
    KINDS,
    Expectation,
    ExpectationError,
    drift,
    entry,
    fingerprint,
    parse_expectations,
)
from backend.modules.permissions.view_as.holds import held_from
from backend.modules.permissions.view_as.routine_drift import (
    MOST_LISTED,
    accept_routine,
    seen_before,
    split_routine,
    still_listed,
)
from backend.modules.permissions.view_as.visibility import GrantRules

logger = logging.getLogger(__name__)

RESULT_KIND = "persona_checks"
SCHEDULE_EVERY = timedelta(hours=24)
TRIGGERS = ("schedule", "deploy", "access_changed", "expectations_changed", "manual", "confirm")
# Work that changes who opens what. Once it finishes, the project is checked again.
ACCESS_CHANGING_KINDS = frozenset(
    {
        "record",
        "principal",
        "rule_apply",
        "rule_remove",
        "sharing_apply",
        "source_propagate",
        "input_approve",
        "library_offboard",
    }
)
SessionFactory = Callable[[], Session]
Opened = dict[str, dict[str, set[str]]]


class CheckConflict(ValueError):
    """The check changed since the administrator read it."""


class UnknownDrift(ValueError):
    """An administrator named a persona and kind of record the last check did not list."""


def settled(session: Session, project_id: uuid.UUID) -> bool:
    """Every rule applied and no work that changes access still queued for the project."""
    return (
        _applying(session, project_id) == 0
        and not session.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM access_work WHERE project_id = :p "
                "AND kind = ANY(:kinds) AND status IN ('queued', 'running', 'cancelling'))"
            ),
            {"p": project_id, "kinds": sorted(ACCESS_CHANGING_KINDS)},
        ).scalar_one()
    )


def mark_changed(session: Session, project_ids: Iterable[uuid.UUID]) -> None:
    """Note that access moved in these projects, so their personas are checked once it settles."""
    ids = sorted(set(project_ids), key=str)
    if not ids:
        return
    session.execute(
        text(
            "INSERT INTO access_check_states(id, tenant_id, project_id, dirty_since) "
            "SELECT gen_random_uuid(), p.tenant_id, p.id, now() FROM projects p "
            "WHERE p.id = ANY(CAST(:ids AS uuid[])) "
            "AND EXISTS (SELECT 1 FROM access_personas a WHERE a.project_id = p.id) "
            "ON CONFLICT (project_id) DO UPDATE "
            "SET dirty_since = coalesce(access_check_states.dirty_since, excluded.dirty_since)"
        ),
        {"ids": [str(value) for value in ids]},
    )


def _running(session: Session, project_id: uuid.UUID) -> bool:
    return bool(
        session.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM access_work WHERE project_id = :p "
                "AND kind = 'check_access' AND payload ? 'persona_checks' "
                "AND status IN ('queued', 'running', 'cancelling'))"
            ),
            {"p": project_id},
        ).scalar_one()
    )


def due_trigger(
    state: AccessCheckState, *, now: datetime, git_sha: str | None, is_settled: Callable[[], bool]
) -> str | None:
    """Why this project's personas should be checked now, or None."""
    if state.dirty_since is not None and is_settled():
        return "access_changed"
    if state.checked_at is None or state.checked_at <= now - SCHEDULE_EVERY:
        return "schedule"
    if git_sha and state.git_sha != git_sha:
        return "deploy"
    if state.confirm_due_at is not None and state.confirm_due_at <= now:
        return "confirm"
    return None


def enqueue(
    session: Session,
    project_id: uuid.UUID,
    trigger: str,
    requested_by: uuid.UUID | None,
) -> uuid.UUID | None:
    """Queue a check unless one is already queued or running; returns the new job."""
    if trigger not in TRIGGERS:
        raise ValueError(f"unknown persona check trigger {trigger!r}")
    if _running(session, project_id):
        return None
    state = _state(session, project_id)
    state.dirty_since = None
    job_id = work.enqueue_job(
        session, project_id, "check_access", {"persona_checks": trigger}, requested_by
    )
    state.job_id = job_id
    session.add(state)
    return job_id


def schedule_due(open_session: SessionFactory, *, git_sha: str | None) -> int:
    """Queue a check for every project that is due one; returns how many were queued.

    One query narrows to projects with personas that changed, were never
    checked, were checked too long ago, were checked by other code, or hold
    a problem waiting to be confirmed; ``due_trigger`` then decides under the
    row lock.
    """
    now = utcnow()
    with open_session() as session:
        candidates = list(
            session.execute(
                text(
                    "SELECT DISTINCT a.project_id FROM access_personas a "
                    "LEFT JOIN access_check_states s ON s.project_id = a.project_id "
                    "WHERE s.id IS NULL OR s.dirty_since IS NOT NULL OR s.checked_at IS NULL "
                    "OR s.checked_at <= CAST(:stale AS timestamptz) "
                    "OR (CAST(:sha AS text) IS NOT NULL AND s.git_sha IS DISTINCT FROM :sha) "
                    "OR s.confirm_due_at <= CAST(:now AS timestamptz)"
                ),
                {"stale": now - SCHEDULE_EVERY, "sha": git_sha, "now": now},
            ).scalars()
        )
    queued = 0
    for project_id in candidates:
        with open_session() as session:
            session.execute(
                text(
                    "INSERT INTO access_check_states(id, tenant_id, project_id) "
                    "SELECT gen_random_uuid(), tenant_id, id FROM projects WHERE id = :p "
                    "ON CONFLICT (project_id) DO NOTHING"
                ),
                {"p": project_id},
            )
            state = session.exec(
                select(AccessCheckState)
                .where(AccessCheckState.project_id == project_id)
                .with_for_update(skip_locked=True)
            ).first()
            if state is None:
                continue
            trigger = due_trigger(
                state,
                now=now,
                git_sha=git_sha,
                is_settled=lambda: settled(session, project_id),
            )
            if trigger is None or enqueue(session, project_id, trigger, None) is None:
                session.rollback()
                continue
            session.commit()
            queued += 1
    return queued


def _state(session: Session, project_id: uuid.UUID, *, lock: bool = False) -> AccessCheckState:
    query = select(AccessCheckState).where(AccessCheckState.project_id == project_id)
    if lock:
        # Locked to write, so read what other sessions committed since, not the cached row.
        query = query.with_for_update().execution_options(populate_existing=True)
    row = session.exec(query).first()
    if row is not None:
        return row
    project = session.get(Project, project_id)
    assert project is not None
    row = AccessCheckState(tenant_id=project.tenant_id, project_id=project_id)
    session.add(row)
    session.flush()
    return row


def _scan_groups(
    personas: list[AccessPersona], known: list[Group], accepted: dict[str, Any], names: Names
) -> list[Group]:
    """Every kind of record to count: restricted ones, and those named by an expectation or
    by what was accepted, even when no rule restricts them now.

    Records no rule restricts are open to everyone in the project. An
    expectation that a persona opens none of them must see them, and removing
    the last rule on a kind of record is drift for every persona that opened
    only some.
    """
    have = {group.key for group in known}
    keys = [str(item.get("group") or "") for row in personas for item in row.expectations]
    keys += [key for groups in accepted.values() for key in groups]
    extra: dict[str, Group] = {}
    for key in keys:
        kind, _, entity_type = key.partition(":")
        if key in have or key in extra or kind not in KINDS:
            continue
        typed = None if entity_type in ("", "*") else entity_type
        singular = names.type_name(typed, kind)
        extra[key] = Group(key, kind, typed, singular, plural(singular))
    return sorted(
        [*known, *extra.values()], key=lambda group: (group.entity_type is None, group.key)
    )


def _created_at(session: Session, model: AccessModel, record_ids: set[str]) -> dict[str, float]:
    """When each of these records was created, as epoch seconds, one query per kind of record.

    Kinds without a ``created_at`` column are left out: none of their records
    counts as new.
    """
    by_kind: dict[str, list[str]] = defaultdict(list)
    for rid in record_ids:
        by_kind[model.groups[model.records[rid][1]].asset_kind].append(rid)
    created: dict[str, float] = {}
    for kind, ids in by_kind.items():
        table = table_of(AssetKind(kind))
        if not _has_column(session, table, "created_at"):
            continue
        created.update(
            (str(rid), float(at))
            for rid, at in session.execute(
                text(
                    f"SELECT id, extract(epoch FROM created_at) FROM {table} "
                    "WHERE id = ANY(CAST(:ids AS uuid[]))"
                ),
                {"ids": ids},
            ).all()
        )
    return created


@dataclass(frozen=True)
class ApprovedChange:
    change_set_id: str
    title: str
    at: datetime
    groups: frozenset[str]


def _approved_changes(session: Session, project_id: uuid.UUID, since: str) -> list[ApprovedChange]:
    """Access changes a person applied or reverted after ``since``, newest first.

    A change explains drift only in the kinds of record its preview covered;
    a change without a preview explains none.
    """
    rows = session.execute(
        text(
            "SELECT c.id, c.title, c.status, c.decided_at, c.reverted_at, "
            "coalesce((SELECT jsonb_agg(g->>'key') FROM jsonb_array_elements("
            "coalesce(w.result->'groups', '[]'::jsonb)) g), '[]'::jsonb) AS groups "
            "FROM access_change_sets c JOIN access_work w "
            "ON w.id = c.preview_job_id AND w.project_id = c.project_id "
            "WHERE c.project_id = :p AND c.status IN ('applied', 'reverted') "
            "AND (c.decided_at > CAST(:since AS timestamptz) OR (c.status = 'reverted' "
            "AND c.reverted_at > CAST(:since AS timestamptz)))"
        ),
        {"p": project_id, "since": since},
    ).all()
    after = datetime.fromisoformat(since)
    found: list[ApprovedChange] = []
    for change_id, title, status, decided_at, reverted_at, groups in rows:
        keys = frozenset(str(key) for key in groups)
        for moment in (decided_at, reverted_at if status == "reverted" else None):
            if moment is not None and moment > after:
                found.append(ApprovedChange(str(change_id), title, moment, keys))
    return sorted(found, key=lambda change: change.at, reverse=True)


def _explaining(changes: list[ApprovedChange], group: str, since: str) -> ApprovedChange | None:
    after = datetime.fromisoformat(since)
    return next(
        (change for change in changes if change.at > after and group in change.groups), None
    )


def _violations(
    personas: list[AccessPersona], opened: Opened, every: dict[str, set[str]]
) -> list[dict[str, Any]]:
    found = []
    for row in personas:
        try:
            expectations: list[Expectation] = parse_expectations(row.expectations)
        except ExpectationError as exc:
            logger.warning("Persona %s has expectations that cannot be checked: %s", row.id, exc)
            continue
        mine = opened[str(row.id)]
        for expectation in expectations:
            opens = mine.get(expectation.group, set())
            all_records = every.get(expectation.group, set())
            records = expectation.broken(opens, all_records)
            if records is None:
                continue
            found.append(
                {
                    "persona_id": str(row.id),
                    "persona": row.name,
                    **expectation.as_json(),
                    "count": len(opens),
                    "total": len(all_records),
                    "records": records,
                }
            )
    return found


@dataclass
class Comparison:
    baseline: dict[str, Any]
    drifted: list[dict[str, Any]]
    explained: list[dict[str, Any]]


def _compare(
    session: Session,
    project_id: uuid.UUID,
    model: AccessModel,
    personas: list[AccessPersona],
    previous: dict[str, Any],
    observed: dict[str, Any],
    opened: Opened,
    every: dict[str, set[str]],
) -> Comparison:
    """Drift of each persona from what was accepted, and the next accepted snapshot."""
    oldest = min(
        (accepted["as_of"] for groups in previous.values() for accepted in groups.values()),
        key=datetime.fromisoformat,
        default=None,
    )
    changes = _approved_changes(session, project_id, oldest) if oldest else []
    unaccepted = {
        rid
        for pid, groups in previous.items()
        for group, accepted in groups.items()
        if accepted["coverage"] == "some" and pid in opened
        for rid in opened[pid].get(group, set()) - set(accepted["ids"])
    }
    created_at = _created_at(session, model, unaccepted) if unaccepted else {}
    baseline: dict[str, Any] = {}
    drifted: list[dict[str, Any]] = []
    explained: list[dict[str, Any]] = []
    for row in personas:
        pid = str(row.id)
        baseline[pid] = {}
        for group, now in observed[pid].items():
            accepted = previous.get(pid, {}).get(group)
            if accepted is None:
                baseline[pid][group] = {**now, "because": "first_seen"}
                continue
            opens = opened[pid].get(group, set())
            as_of = datetime.fromisoformat(accepted["as_of"]).timestamp()
            created_since = {rid for rid in opens if created_at.get(rid, as_of) > as_of}
            moved = drift(accepted, opens, every.get(group, set()), created_since)
            if not moved:
                baseline[pid][group] = {**accepted, **now}
                continue
            change = _explaining(changes, group, accepted["as_of"])
            if change is None:
                baseline[pid][group] = accepted
                drifted.append(
                    {
                        "persona_id": pid,
                        "persona": row.name,
                        "group": group,
                        "gained": moved.gained,
                        "lost": moved.lost,
                    }
                )
                continue
            baseline[pid][group] = {
                **now,
                "because": "change_set",
                "change_set_id": change.change_set_id,
            }
            explained.append(
                {
                    "persona_id": pid,
                    "persona": row.name,
                    "group": group,
                    "gained": len(moved.gained),
                    "lost": len(moved.lost),
                    "change_set_id": change.change_set_id,
                    "change_title": change.title,
                }
            )
    return Comparison(baseline, drifted, explained)


def _held_as_accepted(model: AccessModel, held: set[str], accepted: dict[str, Any]) -> set[str]:
    """The held records this persona was accepted to open.

    A record is held while its access is worked out, typically as it is
    rewritten, and nobody opens it meanwhile. That is not a change in who may
    open it, so each held record counts as it was last accepted.
    """
    kept: set[str] = set()
    for rid in held & set(model.records):
        prior = accepted.get(model.records[rid][1])
        if prior is not None and (
            prior["coverage"] == "all" or (prior["coverage"] == "some" and rid in prior["ids"])
        ):
            kept.add(rid)
    return kept


def _every(model: AccessModel) -> dict[str, set[str]]:
    every: dict[str, set[str]] = defaultdict(set)
    for rid, (_, group, _) in model.records.items():
        every[group].add(rid)
    return dict(every)


def _listed(*lists: Iterable[dict[str, Any]]) -> set[str]:
    """Every record a violation or drift lists."""
    wanted: set[str] = set()
    for items in lists:
        for item in items:
            for key in ("records", "gained", "lost"):
                value = item.get(key)
                if isinstance(value, list):
                    wanted.update(value)
    return wanted


def _names(
    session: Session, project_id: uuid.UUID, model: AccessModel, wanted: set[str]
) -> dict[str, str]:
    """The name of each listed record. A record without one is named for what it links,
    or as one of its kind, never by its id."""
    named: dict[str, str] = {}
    unnamed: dict[str, Group] = {}
    for rid in sorted(wanted & set(model.records)):
        name, key, _ = model.records[rid]
        # Records without a name carry their id as one (see ``build_records``).
        if name == rid:
            unnamed[rid] = model.groups[key]
        else:
            named[rid] = name
    linked = relationship_names(
        session,
        project_id,
        {rid for rid, kind in unnamed.items() if kind.asset_kind == "relationship"},
    )
    for rid, kind in unnamed.items():
        named[rid] = linked.get(rid) or f"An unnamed {kind.singular}"
    return named


def run_persona_checks(session: Session, item: WorkItem, progress: Progress) -> dict[str, Any]:
    """Check every persona of the project; the governance worker runs this."""
    assert item.project_id is not None
    project_id = item.project_id
    trigger = str(item.payload["persona_checks"])
    if not settled(session, project_id):
        mark_changed(session, [project_id])
        return {
            "kind": RESULT_KIND,
            "skipped": "Access is still being applied. The check runs again once it finishes.",
        }
    personas = list(
        session.exec(
            select(AccessPersona)
            .where(AccessPersona.project_id == project_id)
            .order_by(col(AccessPersona.name))
        ).all()
    )
    names = load_names(session, project_id)
    stored = list_rules(session, project_id)
    accepted = _state(session, project_id).baseline
    groups = _scan_groups(personas, classified_groups(stored, names), accepted, names)
    built = build_records(session, project_id, Scope(groups), None, None, progress)
    if built is None:
        return {"cancelled": True}
    model = built[0]
    visible = database_visible(session, project_id, model)
    rules = GrantRules(session, project_id)
    every = _every(model)
    on_hold: dict[str, set[str]] = defaultdict(set)
    for rid in visible.held & set(model.records):
        on_hold[model.records[rid][1]].add(rid)
    as_of = utcnow().isoformat()
    opened: Opened = {}
    observed: dict[str, Any] = {}
    reach: dict[str, bool] = {}
    for done, row in enumerate(personas, start=1):
        # Keeps the lease alive across many personas, and honours a cancel.
        if not progress.step(len(model.records) + done):
            return {"cancelled": True}
        pid = str(row.id)
        reach[pid], opens, _ = persona_reads(session, project_id, model, visible, rules, row)
        if reach[pid]:
            opens |= _held_as_accepted(model, visible.held, accepted.get(pid, {}))
        mine: dict[str, set[str]] = defaultdict(set)
        for rid in opens:
            mine[model.records[rid][1]].add(rid)
        opened[pid] = dict(mine)
        observed[pid] = {
            key: {
                **entry(mine.get(key, set()), every.get(key, set()), as_of),
                "held_from": held_from(accepted.get(pid, {}).get(key), on_hold.get(key, set())),
            }
            for key in model.groups
        }
    state = _state(session, project_id, lock=True)
    recent = state.checked_at is not None and state.checked_at > utcnow() - SCHEDULE_EVERY
    if state.dirty_since is not None and recent:
        # Access work started while this check read; what it found may be half applied.
        # A project busy for a whole day is still checked: confirming then guards it.
        return {
            "kind": RESULT_KIND,
            "skipped": "Access changed while checking. The check runs again once it finishes.",
        }
    comparison = _compare(
        session, project_id, model, personas, state.baseline, observed, opened, every
    )
    now = utcnow()
    found = confirm(
        {"violations": _violations(personas, opened, every), "drift": comparison.drifted},
        state.result,
        now,
    )
    every_drift = [*found.failing["drift"], *found.confirming["drift"]]
    record_names = _names(session, project_id, model, _listed(every_drift))
    drift_reasons(
        session,
        project_id,
        model,
        visible.held,
        rules,
        stored,
        names,
        personas,
        reach,
        every_drift,
        state.baseline,
        record_names,
    )
    lately = still_listed(state.result, {str(row.id) for row in personas}, now)
    routine, found.failing["drift"] = split_routine(
        session, project_id, found.failing["drift"], state.baseline, observed, lately
    )
    # The same problem with other records is looked at once more before it is accepted.
    found.confirming["drift"] += [
        {**item, "first_seen": now.isoformat()}
        for item in routine
        if not seen_before(item, state.result)
    ]
    routine = [item for item in routine if seen_before(item, state.result)]
    settled_now = accept_routine(routine, comparison.baseline, observed, now)
    every_drift = [*found.failing["drift"], *found.confirming["drift"]]
    listed = _listed(found.failing["violations"], every_drift, found.confirming["violations"])
    result = {
        "kind": RESULT_KIND,
        "groups": [group.as_json() for group in model.groups.values()],
        "personas": [
            {
                "id": str(row.id),
                "name": row.name,
                "opens_project": reach[str(row.id)],
                "expectations": row.expectations,
                "groups": {
                    key: {"count": value["count"], "total": value["total"]}
                    for key, value in observed[str(row.id)].items()
                },
            }
            for row in personas
        ],
        "records_on_hold": len(visible.held),
        "violations": found.failing["violations"],
        "drift": found.failing["drift"],
        "confirming": found.confirming,
        "explained": comparison.explained,
        "routine": [*settled_now, *lately][:MOST_LISTED],
        "names": _names(session, project_id, model, listed),
    }
    state.confirm_due_at = found.due_at()
    if settled_now:
        record_event(
            session=session,
            event_type="access.persona_checks.routine",
            target_type="project",
            target_id=str(project_id),
            details={"trigger": trigger, "accepted": settled_now},
            required=True,
            defer_commit=True,
        )
    _save(session, state, result, observed, comparison.baseline, trigger)
    return {"kind": RESULT_KIND, "status": state.status, "fingerprint": state.fingerprint}


def _save(
    session: Session,
    state: AccessCheckState,
    result: dict[str, Any],
    observed: dict[str, Any],
    baseline: dict[str, Any],
    trigger: str,
) -> None:
    from backend.config import settings
    from backend.modules.permissions.view_as.check_alerts import alert_if_new

    previous = state.result
    state.result = result
    state.observed = observed
    state.baseline = baseline
    _set_fingerprint(state)
    state.checked_at = utcnow()
    state.trigger = trigger
    state.git_sha = settings.git_sha or None
    session.add(state)
    session.flush()
    alert_if_new(session, state, previous)


def _set_fingerprint(state: AccessCheckState) -> None:
    state.fingerprint = fingerprint(
        state.result.get("violations", []), state.result.get("drift", [])
    )
    state.status = "failing" if state.fingerprint else "passing"


def accept_drift(
    session: Session,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    expected: str,
    only: list[tuple[str, str]] | None = None,
) -> list[dict[str, str]]:
    """Accept unexplained drift of the last check as what each persona should open.

    ``only`` names the (persona, kind of record) pairs to accept; None accepts
    every one. ``expected`` is the fingerprint the administrator reviewed; a
    check that found something else since is refused instead of accepted
    unseen. Expectations are never accepted away. Returns the persona and kind
    of record of each accepted drift. The caller commits.
    """
    from backend.modules.permissions.view_as.check_alerts import alert_key

    state = _state(session, project_id, lock=True)
    if not state.fingerprint or state.fingerprint != expected:
        raise CheckConflict("The check found something new since you looked. Review it again.")
    drifted = state.result.get("drift", [])
    listed = {(item["persona_id"], item["group"]) for item in drifted}
    chosen = listed if only is None else set(only)
    if not chosen <= listed:
        raise UnknownDrift("The last check did not list one of those changes.")
    accepted: list[dict[str, str]] = []
    kept: list[dict[str, Any]] = []
    for item in drifted:
        if (item["persona_id"], item["group"]) in chosen:
            accepted.append({"persona_id": item["persona_id"], "group": item["group"]})
        else:
            kept.append(item)
    accepted_at = utcnow().isoformat()
    for item in accepted:
        pid, group = item["persona_id"], item["group"]
        now = state.observed.get(pid, {}).get(group)
        if now is None:
            continue
        state.baseline = {
            **state.baseline,
            pid: {
                **state.baseline.get(pid, {}),
                group: {
                    **now,
                    "because": "accepted",
                    "accepted_by": str(user_id),
                    "accepted_at": accepted_at,
                },
            },
        }
    state.result = {**state.result, "drift": kept}
    _set_fingerprint(state)
    # Those who accepted have seen what is left; it does not alert again.
    state.alerted_fingerprint = alert_key(state.result)
    session.add(state)
    session.flush()
    return accepted


def state_json(session: Session, project_id: uuid.UUID) -> dict[str, Any]:
    """The last check and whether another is queued, for the Checks screen."""
    row = session.exec(
        select(AccessCheckState).where(AccessCheckState.project_id == project_id)
    ).first()
    pending = None
    if row is not None and row.job_id is not None:
        job = work.get_job(session, project_id, row.job_id)
        if job is not None and job["status"] in ("queued", "running", "cancelling"):
            pending = {"job_id": str(row.job_id), "status": job["status"]}
        elif job is not None and job["status"] == "failed":
            pending = {"job_id": str(row.job_id), "status": "failed", "error": job["error"]}
    if row is None:
        return {
            "status": None,
            "checked_at": None,
            "confirm_after_seconds": int(CONFIRM_AFTER.total_seconds()),
            "pending": pending,
            "result": None,
        }
    return {
        "status": row.status if row.checked_at else None,
        "checked_at": row.checked_at.isoformat() if row.checked_at else None,
        "trigger": row.trigger,
        "fingerprint": row.fingerprint,
        "waiting_for_access": row.dirty_since is not None,
        "confirm_after_seconds": int(CONFIRM_AFTER.total_seconds()),
        "pending": pending,
        "result": row.result or None,
    }


__all__ = [
    "ACCESS_CHANGING_KINDS",
    "RESULT_KIND",
    "SCHEDULE_EVERY",
    "TRIGGERS",
    "CheckConflict",
    "UnknownDrift",
    "accept_drift",
    "due_trigger",
    "enqueue",
    "mark_changed",
    "run_persona_checks",
    "schedule_due",
    "settled",
    "state_json",
]
