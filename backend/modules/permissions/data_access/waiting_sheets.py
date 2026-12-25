"""The sheets that hold records back from people, gathered per sheet.

Three things make a sheet wait for someone to confirm it. Records it wrote are
held because an access rule reading them has no confirmation that covers them
(``lodge_access_waiting_sources``). Its latest automatic refresh was refused
for the same reason before it wrote anything, so no record is held but its
updates wait (``_refused_sheets``). Or a rule that trusted it no longer does,
which would refuse its next refresh (``_lapsed_sheets``). ``source_trust``
turns these into what a person sees and confirms.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.modules.ontology.tabular_mapping.common import normalized_row_filter
from backend.modules.permissions.data_access.classification import EDITED_IN_LODGE
from backend.modules.permissions.data_access.input_approvals import (
    approvable_mapping_sql,
    confirmed_mapping_rules,
    current_approvals,
    input_review_required,
)
from backend.modules.permissions.data_access.rule_store import (
    RuleNotFound,
    StoredRule,
    get_rule,
    related_paths,
)
from backend.modules.permissions.data_access.rules import ClassificationRule, GrantRule


@dataclass
class SheetRule:
    stored: StoredRule
    records: int = 0
    # The sheet's own revisions need confirming (it is the active sheet).
    needs_mapping: bool = False
    # Records written in Lodge or by an earlier version of the sheet need
    # confirming as they are now; no later sync will rewrite them.
    needs_existing: bool = False


@dataclass
class Sheet:
    key: str
    mapping_id: uuid.UUID | None
    name: str
    makes: str | None
    rules: dict[uuid.UUID, SheetRule] = field(default_factory=dict)
    # Hidden records by type, per rule: a sheet shows each type's largest count.
    types: dict[str, dict[uuid.UUID, int]] = field(default_factory=dict)
    # The sheet's latest automatic refresh was refused for unapproved input:
    # it wrote nothing, so it may hide no record, yet its updates wait.
    paused: bool = False
    # The (rule, hold source) pairs whose held records this sheet stands for,
    # so each held record can be listed under the sheet that confirms it.
    sources: set[tuple[uuid.UUID, uuid.UUID]] = field(default_factory=set)


# A mapping as a sheet: its table's name, what it makes, and whether it is the
# live version someone can confirm.
_MAPPING_SELECT = (
    "SELECT m.id,m.datatable_id,m.project_branch_id,m.status,m.name,m.mapping_config,"
    "d.display_name AS table_name,"
    f"(m.status='active' AND {approvable_mapping_sql('m')}) AS usable "
    "FROM tabular_ontology_mappings m LEFT JOIN data_tables d ON d.id=m.datatable_id "
)


def _mapping_rows(session: Session, project_id: uuid.UUID, ids: list[uuid.UUID]) -> dict:
    rows = session.execute(
        text(_MAPPING_SELECT + "WHERE m.project_id=:p AND m.id=ANY(:ids)"),
        {"p": project_id, "ids": ids},
    ).mappings()
    return {row["id"]: row for row in rows}


def _successor(session: Session, project_id: uuid.UUID, old: Any) -> Any | None:
    """The active mapping that replaced ``old``: same table, record type and rows."""
    config = old["mapping_config"] or {}
    mapping_scope = same_scope_sql(
        "m.project_branch_id",
        ":branch",
        left_table="tabular_ontology_mappings",
        right_table="tabular_ontology_mappings",
    )
    candidates = session.execute(
        text(
            _MAPPING_SELECT
            + "WHERE m.project_id=:p AND m.datatable_id=:table AND m.status='active' "
            f"AND {mapping_scope} "
            "AND coalesce(m.mapping_config->>'entity_type','')=:entity_type "
            f"AND {approvable_mapping_sql('m')} ORDER BY m.version DESC"
        ),
        {
            "p": project_id,
            "table": old["datatable_id"],
            "branch": old["project_branch_id"],
            "entity_type": str(config.get("entity_type") or ""),
        },
    ).mappings()
    wanted = normalized_row_filter(config)
    for row in candidates:
        if normalized_row_filter(row["mapping_config"]) == wanted:
            return row
    return None


def _sheet_of(row: Any) -> Sheet:
    return Sheet(
        key=str(row["id"]),
        mapping_id=row["id"],
        name=str(row["table_name"] or row["name"]),
        makes=(row["mapping_config"] or {}).get("entity_type") or None,
    )


def _enabled_rule(session: Session, project_id: uuid.UUID, rule_id: uuid.UUID) -> StoredRule | None:
    try:
        found = get_rule(session, project_id, rule_id)
    except RuleNotFound:
        return None
    return found if found.enabled else None


# Mappings whose latest run the database refused for unapproved access input,
# with the rule it named. Approving the mapping releases the run's marker.
_REFUSED_SELECT = (
    "SELECT m.id AS mapping_id,"
    "latest.execution_options->CAST(:option AS text)->>'rule_id' AS rule_id "
    "FROM tabular_ontology_mappings m CROSS JOIN LATERAL (SELECT r.status,"
    "r.execution_options FROM tabular_ontology_materialization_runs r "
    "WHERE r.mapping_id=m.id AND r.project_id=m.project_id "
    "ORDER BY r.created_at DESC,r.id DESC LIMIT 1) latest "
    "WHERE m.project_id=:p AND m.status='active' AND latest.status='failed' "
    "AND latest.execution_options->CAST(:option AS text)->>'kind'=:kind"
)


class _Rules:
    """The project's enabled rules and the sheets each trusts now, each read once."""

    def __init__(self, session: Session, project_id: uuid.UUID) -> None:
        self._session = session
        self._project_id = project_id
        self._stored: dict[uuid.UUID, StoredRule | None] = {}
        self._trusted: dict[uuid.UUID, set[uuid.UUID | None]] = {}

    def get(self, rule_id: uuid.UUID) -> StoredRule | None:
        if rule_id not in self._stored:
            self._stored[rule_id] = _enabled_rule(self._session, self._project_id, rule_id)
        return self._stored[rule_id]

    def trusts(self, stored: StoredRule, mapping_id: uuid.UUID) -> bool:
        if stored.id not in self._trusted:
            self._trusted[stored.id] = set(
                self._session.scalars(
                    text("SELECT mapping_id FROM access_input_approvals WHERE id=ANY(:ids)"),
                    {"ids": current_approvals(self._session, stored)},
                )
            )
        return mapping_id in self._trusted[stored.id]


# The newest confirmation of each sheet for each enabled rule, at any version.
_NEWEST_CONFIRMATION = (
    "SELECT DISTINCT ON (a.rule_id,a.mapping_id) a.rule_id,a.mapping_id,"
    "a.revoked_at IS NOT NULL AS withdrawn FROM access_input_approvals a "
    "JOIN access_rules r ON r.id=a.rule_id AND r.enabled "
    "WHERE a.project_id=:p AND a.source_kind='mapping' "
    "ORDER BY a.rule_id,a.mapping_id,a.created_at DESC,a.id"
)


def _may_feed(rule: ClassificationRule | GrantRule, mapping: Any) -> bool:
    """Whether the rule can still read what this sheet writes.

    Only a rule that names its record types and follows no link is certain not
    to read a sheet of another type.
    """
    if isinstance(rule, GrantRule) or not rule.selector.entity_types or related_paths([rule]):
        return True
    return (mapping["mapping_config"] or {}).get("entity_type") in rule.selector.entity_types


def _lapsed_sheets(
    session: Session, project_id: uuid.UUID, sheets: dict[str, Sheet], rules: _Rules
) -> None:
    """Add sheets a rule trusted until the rule, the sheet or its approver changed.

    Nothing has gone wrong yet: the records stay as they were and the next
    refresh would be the first to be refused. Listing the sheet now asks for
    the one confirmation it needs before anything stops. A sheet whose mapping
    was replaced is asked for as the mapping that replaced it. One somebody
    withdrew is not asked for: that was a decision. Neither is one the rule
    stopped reading.
    """
    newest = {
        (row.rule_id, row.mapping_id): row.withdrawn
        for row in session.execute(text(_NEWEST_CONFIRMATION), {"p": project_id})
    }
    mappings = _mapping_rows(session, project_id, list({mapping for _, mapping in newest}))
    successors: dict[uuid.UUID, Any | None] = {}
    for (rule_id, mapping_id), withdrawn in newest.items():
        stored = rules.get(rule_id)
        mapping = mappings.get(mapping_id)
        if withdrawn or mapping is None or stored is None:
            continue
        if not input_review_required(stored.rule):
            continue
        if not mapping["usable"]:
            if mapping_id not in successors:
                successors[mapping_id] = _successor(session, project_id, mapping)
            mapping = successors[mapping_id]
            if mapping is None or newest.get((rule_id, mapping["id"])):
                continue
        if not _may_feed(stored.rule, mapping) or rules.trusts(stored, mapping["id"]):
            continue
        sheet = sheets.setdefault(str(mapping["id"]), _sheet_of(mapping))
        sheet.rules.setdefault(stored.id, SheetRule(stored)).needs_mapping = True


def _refused_sheets(
    session: Session, project_id: uuid.UUID, sheets: dict[str, Sheet], rules: _Rules
) -> None:
    """Add sheets whose automatic refresh was refused because a rule's confirmation is missing.

    The refused run wrote nothing, so no held record names the sheet. The rules
    it waits on are the one the refusal named and every rule whose confirmation
    of the sheet no longer counts (the sheet changed, or a sync re-pinned it).
    """
    from backend.modules.ontology.projection.materialization_deterministic_failure import (
        DETERMINISTIC_FAILURE_OPTION,
        UNAPPROVED_ACCESS_INPUT,
    )

    refused = session.execute(
        text(_REFUSED_SELECT),
        {"p": project_id, "option": DETERMINISTIC_FAILURE_OPTION, "kind": UNAPPROVED_ACCESS_INPUT},
    ).all()
    ids = [row.mapping_id for row in refused]
    mappings = _mapping_rows(session, project_id, ids)
    confirmed: dict[uuid.UUID, set[uuid.UUID]] = {}
    for mapping_id, rule_id in confirmed_mapping_rules(session, project_id, ids):
        confirmed.setdefault(mapping_id, set()).add(rule_id)
    for row in refused:
        mapping = mappings.get(row.mapping_id)
        if mapping is None or not mapping["usable"]:
            continue
        candidates = set(confirmed.get(row.mapping_id, ()))
        try:
            candidates.add(uuid.UUID(row.rule_id))
        except (TypeError, ValueError):
            pass
        for rule_id in sorted(candidates, key=str):
            stored = rules.get(rule_id)
            if stored is None or rules.trusts(stored, row.mapping_id):
                continue
            sheet = sheets.setdefault(str(mapping["id"]), _sheet_of(mapping))
            sheet.paused = True
            sheet.rules.setdefault(stored.id, SheetRule(stored)).needs_mapping = True


def collect_sheets(session: Session, project_id: uuid.UUID) -> tuple[dict[str, Sheet], int]:
    """Held records grouped by the sheet a person would confirm, and those being checked.

    Also sheets holding no record whose automatic refresh was refused for a
    missing confirmation (``_refused_sheets``) or would be (``_lapsed_sheets``).
    """
    rows = session.execute(
        text(
            "SELECT rule_id,mapping_id,record_type,records "
            "FROM public.lodge_access_waiting_sources(:p)"
        ),
        {"p": project_id},
    ).all()
    recorded = sorted(
        {row.mapping_id for row in rows if row.mapping_id not in (None, EDITED_IN_LODGE)}, key=str
    )
    mappings = _mapping_rows(session, project_id, recorded)
    sheets: dict[str, Sheet] = {}
    rules = _Rules(session, project_id)
    checking = 0
    for row in rows:
        if row.mapping_id is None:
            checking += int(row.records)
            continue
        stored = rules.get(row.rule_id)
        if stored is None:
            continue
        mapping = mappings.get(row.mapping_id)
        if row.mapping_id == EDITED_IN_LODGE or mapping is None:
            # A sheet that was deleted, or that row policies hide from this
            # person, is named as such rather than as edits made in Lodge.
            key = "lodge" if row.mapping_id == EDITED_IN_LODGE else str(row.mapping_id)
            name = "Edited in Lodge" if key == "lodge" else "A sheet you cannot open"
            sheet = sheets.setdefault(key, Sheet(key, None, name, None))
            entry = sheet.rules.setdefault(stored.id, SheetRule(stored))
            entry.needs_existing = True
        elif mapping["usable"]:
            sheet = sheets.setdefault(str(mapping["id"]), _sheet_of(mapping))
            entry = sheet.rules.setdefault(stored.id, SheetRule(stored))
            entry.needs_mapping = True
        else:
            # Records an earlier version of the sheet wrote. Confirming the
            # sheet as it is now covers its next syncs; the records it wrote
            # before are confirmed as they are.
            successor = _successor(session, project_id, mapping)
            sheet = (
                sheets.setdefault(str(successor["id"]), _sheet_of(successor))
                if successor is not None
                else sheets.setdefault(
                    str(mapping["id"]),
                    Sheet(
                        str(mapping["id"]),
                        None,
                        str(mapping["table_name"] or mapping["name"]),
                        None,
                    ),
                )
            )
            entry = sheet.rules.setdefault(stored.id, SheetRule(stored))
            entry.needs_mapping = entry.needs_mapping or successor is not None
            entry.needs_existing = True
        entry.records += int(row.records)
        sheet.sources.add((stored.id, row.mapping_id))
        counts = sheet.types.setdefault(str(row.record_type), {})
        counts[stored.id] = counts.get(stored.id, 0) + int(row.records)
    _refused_sheets(session, project_id, sheets, rules)
    _lapsed_sheets(session, project_id, sheets, rules)
    return sheets, checking


__all__ = ["Sheet", "SheetRule", "collect_sheets"]
