"""The governance job that previews a drafted access change in plain English.

Its result is what an approver reads: for each person, how many records of
each kind they will see before and after, exactly which records they gain and
lose, and warnings for outcomes people rarely intend. It also keeps the "after"
picture so anyone can spot-check one person or one record with a reason.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import replace
from typing import Any

from sqlmodel import Session

from backend.models.access.change_sets import AccessChangeSet
from backend.models.projects.projects import Project
from backend.modules.permissions.access_changes import operations as ops
from backend.modules.permissions.access_changes.apply import ChangeSetError
from backend.modules.permissions.access_changes.draft_state import DraftKeys, DraftState, capture
from backend.modules.permissions.access_changes.input_sources import (
    approval_sentence,
    producing_sources,
)
from backend.modules.permissions.access_changes.language import (
    Names,
    describe_rule,
    load_names,
    outline_rule,
)
from backend.modules.permissions.access_changes.model import AccessModel, visible_digest
from backend.modules.permissions.access_changes.people import project_people
from backend.modules.permissions.access_changes.simulate import (
    RuleMatches,
    after_people,
    attach_live_grants,
    build_records,
    live_grants,
    preview_scope,
    record_groups,
)
from backend.modules.permissions.data_access.governance_rules import Progress
from backend.modules.permissions.data_access.input_approvals import input_review_required
from backend.modules.permissions.data_access.rule_store import list_rules
from backend.modules.permissions.data_access.rules import ClassificationRule, GrantRule
from backend.modules.permissions.data_access.work import WorkItem

RESULT_KIND = "change_set_preview"


def preview_change_set(session: Session, item: WorkItem, progress: Progress) -> dict[str, Any]:
    assert item.project_id is not None
    change = session.get(AccessChangeSet, uuid.UUID(item.payload["change_set_id"]))
    project = session.get(Project, item.project_id)
    if change is None or project is None or change.project_id != project.id:
        return {"kind": RESULT_KIND, "error": "This change no longer exists."}
    operations = ops.load(change.operations)
    drafter = change.requested_by_user_id
    project_id = project.id
    try:
        state = capture(session, project, operations, drafter)
    except ChangeSetError as exc:
        return {"kind": RESULT_KIND, "error": str(exc)}
    project = session.get(Project, project_id)
    assert project is not None
    live_rules = list_rules(session, project_id)
    live_names = load_names(session, project_id)
    facts_changed = any(isinstance(operation, ops.FACT_OPERATIONS) for operation in operations)
    scope = preview_scope(live_rules, state, state.names, facts_changed=facts_changed)
    resolver = DraftKeys(session, project_id, state)
    built = build_records(session, project_id, scope, state, resolver, progress)
    if built is None:
        return {"cancelled": True}
    before, after, matches = built
    people = project_people(session, project_id, extra=state.named_principals)
    grants = live_grants(session, project_id)
    attach_live_grants(before, people, grants, {rule.id: rule for rule in live_rules}, live_names)
    after.people, holders = after_people(
        session, project_id, people, grants, live_rules, state, resolver
    )
    names = dict(state.names.vocabulary)
    names.update(resolver.display)
    after.marking_names = before.marking_names = {str(k): v for k, v in names.items()}
    summary = summarize(before, after)
    # A rule that names one person reads with their name, never "This person".
    rule_names = replace(state.names, people={ref: person.name for ref, person in people.items()})
    rules = _rule_changes(operations, live_rules, state, rule_names, matches, holders)
    return {
        "kind": RESULT_KIND,
        "inputs": _inputs(session, project_id, state),
        "change_set_id": str(change.id),
        "groups": _groups(before, after),
        "people": summary,
        "rules": rules,
        "warnings": warnings(summary, after, rules, _record_words(state)),
        "new_keys": len(resolver.unseen),
        "after": after.as_json(),
    }


def _groups(before: AccessModel, after: AccessModel) -> list[dict[str, Any]]:
    totals = after.totals()
    return [{**group.as_json(), "total": totals.get(key, 0)} for key, group in after.groups.items()]


def summarize(before: AccessModel, after: AccessModel) -> list[dict[str, Any]]:
    """Per person and kind of record: counts before and after, and what changes."""
    seen_before, seen_after = before.visible(), after.visible()
    totals = after.totals()
    people = []
    group_of = {rid: entry[1] for rid, entry in after.records.items()}

    def by_group(records: set[str]) -> dict[str, set[str]]:
        buckets: dict[str, set[str]] = defaultdict(set)
        for rid in records:
            buckets[group_of[rid]].add(rid)
        return buckets

    for ref, person in after.people.items():
        was = by_group(seen_before.get(ref, set()))
        will = by_group(seen_after.get(ref, set()))
        groups: dict[str, dict[str, Any]] = {}
        for key in after.groups:
            mine_before = was.get(key, set())
            mine_after = will.get(key, set())
            groups[key] = {
                "total": totals.get(key, 0),
                "before": len(mine_before),
                "after": len(mine_after),
                "gained": sorted(mine_after - mine_before),
                "lost": sorted(mine_before - mine_after),
                "after_digest": visible_digest(mine_after),
            }
        people.append(
            {
                "ref": ref,
                "kind": person.kind,
                "principal_id": person.principal_id,
                "name": person.name,
                "email": person.email,
                "role": person.role,
                "administrator": person.administrator,
                "changed": any(item["gained"] or item["lost"] for item in groups.values()),
                "groups": groups,
            }
        )
    return sorted(people, key=lambda item: (not item["changed"], item["name"].casefold()))


def _rule_changes(
    operations: list[ops.Operation],
    live_rules: list[Any],
    state: Any,
    names: Names,
    matches: RuleMatches,
    holders: dict[uuid.UUID, set[str]],
) -> list[dict[str, Any]]:
    live = {stored.id: stored for stored in live_rules}
    drafted = {stored.id: stored for stored in state.rules}
    changes = []
    for operation in operations:
        if isinstance(operation, ops.CreateRule):
            rule_id, change = operation.id, "created"
        elif isinstance(operation, ops.UpdateRule):
            rule_id, change = operation.rule_id, "changed"
        elif isinstance(operation, ops.DeleteRule):
            rule_id, change = operation.rule_id, "deleted"
        elif isinstance(operation, ops.ApproveRuleInputs):
            rule_id, change = operation.rule_id, "inputs_approved"
        elif isinstance(operation, ops.RevokeRuleInputs):
            rule_id, change = operation.rule_id, "inputs_withdrawn"
        else:
            continue
        # Drafts are stored with identifiers, so a created rule always has one.
        assert rule_id is not None
        stored = drafted.get(rule_id) if change != "deleted" else live.get(rule_id)
        if stored is None:
            continue
        entry: dict[str, Any] = {
            "id": str(rule_id),
            "name": stored.name,
            "change": change,
            "enabled": stored.enabled,
            "description": describe_rule(stored.rule, names),
        }
        outline = outline_rule(stored.rule, names)
        if outline is not None:
            entry["outline"] = outline
        if change != "deleted" and stored.enabled:
            if isinstance(stored.rule, ClassificationRule):
                entry["records_matched"] = matches.restricted.get(rule_id, 0)
                entry["records_closed"] = matches.closed.get(rule_id, 0)
            elif isinstance(stored.rule, GrantRule):
                entry["people_given_access"] = len(holders.get(rule_id, ()))
        changes.append(entry)
    return changes


def _record_words(state: DraftState) -> dict[str, str]:
    """Each classification rule's records in words: "athletes", "airports or flight legs"."""
    return {
        str(stored.id): " or ".join(
            group.plural for group in record_groups([stored.rule], state.names)
        )
        or "records"
        for stored in state.rules
        if isinstance(stored.rule, ClassificationRule)
    }


def _inputs(session: Session, project_id: uuid.UUID, state: DraftState) -> list[dict[str, Any]]:
    """Each data-reading rule whose inputs approving this change also approves, in English.

    This mirrors ``apply_inputs.approve_changed_inputs``: the rules the change
    creates or changes, every linked-record grant when it changes links, and
    each rule it approves explicitly, except those whose approvals it withdraws.
    """
    found = []
    for stored in state.rules:
        if not stored.enabled or not input_review_required(stored.rule):
            continue
        if stored.id in state.inputs_revoked:
            continue
        relinked = state.links_changed and isinstance(stored.rule, GrantRule)
        if stored.id not in state.changed_rule_ids and not relinked:
            continue
        sources = (
            producing_sources(session, project_id, stored.rule)
            if isinstance(stored.rule, GrantRule)
            else []
        )
        found.append(
            {
                "rule": str(stored.id),
                "name": stored.name,
                "sources": [source.as_json() for source in sources],
                "message": approval_sentence(stored.name, sources, approved=False),
            }
        )
    return found


# "serious" when someone loses access they had; "review" asks for a second look.
WARNING_SEVERITY = {
    "loses_everything": "serious",
    "administrator_restricted": "serious",
    "rule_closes_records": "serious",
    "rule_matches_nothing": "review",
    "rule_gives_nobody_access": "review",
}


def with_severity(warning: dict[str, Any]) -> dict[str, Any]:
    return {**warning, "severity": WARNING_SEVERITY.get(warning.get("code", ""), "review")}


def warnings(
    people: list[dict[str, Any]],
    after: AccessModel,
    rules: list[dict[str, Any]],
    record_words: dict[str, str],
) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for person in people:
        for key, counts in person["groups"].items():
            group = after.groups[key]
            if counts["before"] and not counts["after"]:
                found.append(
                    {
                        "code": "loses_everything",
                        "ref": person["ref"],
                        "group": key,
                        "message": f"{person['name']} will no longer see any {group.plural}.",
                    }
                )
            elif person["administrator"] and counts["after"] < min(
                counts["before"], counts["total"]
            ):
                found.append(
                    {
                        "code": "administrator_restricted",
                        "ref": person["ref"],
                        "group": key,
                        "message": (
                            f"{person['name']} is an administrator and will see only "
                            f"{counts['after']} of {counts['total']} {group.plural}."
                        ),
                    }
                )
    for rule in rules:
        if rule.get("records_matched") == 0:
            found.append(
                {
                    "code": "rule_matches_nothing",
                    "rule": rule["id"],
                    "message": f"The rule “{rule['name']}” matches no records.",
                }
            )
        if rule.get("records_closed"):
            found.append(
                {
                    "code": "rule_closes_records",
                    "rule": rule["id"],
                    "message": (
                        f"The rule “{rule['name']}” finds no value on "
                        f"{rule['records_closed']} of {rule['records_matched']} "
                        f"{record_words.get(rule['id'], 'records')} it covers, "
                        "so nobody can open them. "
                        "Check that each field it reads exists on those records."
                    ),
                }
            )
        if rule.get("people_given_access") == 0:
            found.append(
                {
                    "code": "rule_gives_nobody_access",
                    "rule": rule["id"],
                    "message": f"The rule “{rule['name']}” gives nobody access.",
                }
            )
    return [with_severity(warning) for warning in found]
