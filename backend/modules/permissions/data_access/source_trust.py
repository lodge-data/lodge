"""Which sheets hold records back from people, and confirming them in one step.

An access rule that reads record content only trusts content someone with
the authority to grant that access has confirmed. Content written by a sheet
(an active tabular mapping) is confirmed per sheet. When a sheet changes,
or a rule starts reading one nobody confirmed, the records it touches are
hidden until someone confirms it.

People do not think in rules and mappings. They think "this sheet changed",
so this module answers per sheet: how many records are hidden, and whether
the person asking may confirm it. Confirming a sheet confirms it for every
rule waiting on it. And when the person who changes a sheet could confirm it
themselves, the change carries the confirmation forward on its own.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.authority import Actor, require
from backend.modules.permissions.data_access.input_approvals import (
    approve_existing_inputs,
    approve_mapping_inputs,
    current_approvals,
    input_needs,
    mapping_revision_sql,
)
from backend.modules.permissions.data_access.rule_store import (
    RuleError,
    StoredRule,
)
from backend.modules.permissions.data_access.waiting_records import named_held_records
from backend.modules.permissions.data_access.waiting_sheets import (
    Sheet,
    SheetRule,
    collect_sheets,
)

logger = logging.getLogger(__name__)

RuleState = Literal["needs_confirmation", "confirming", "releasing"]


@dataclass(frozen=True)
class _Approvals:
    """A rule's current-version approvals: those still working, and those that count.

    ``settling`` is whether the rule has a pass or an approval job queued or
    running, which may yet release what its approvals cover.
    """

    pending: list[Any]
    current: list[Any]
    settling: bool


def _approvals(session: Session, stored: StoredRule) -> _Approvals:
    pending = session.execute(
        text(
            "SELECT a.source_kind,a.mapping_id FROM access_input_approvals a "
            "WHERE a.rule_id=:r AND a.rule_version=:v AND a.completed_at IS NULL "
            "AND a.revoked_at IS NULL AND EXISTS(SELECT 1 FROM access_work w WHERE "
            "w.project_id=a.project_id AND w.kind='input_approve' "
            "AND w.payload->>'approval_id'=a.id::text "
            "AND w.status IN ('queued','running','cancelling'))"
        ),
        {"r": stored.id, "v": stored.version},
    ).all()
    current = session.execute(
        text("SELECT source_kind,mapping_id FROM access_input_approvals WHERE id=ANY(:ids)"),
        {"ids": current_approvals(session, stored)},
    ).all()
    settling = bool(
        session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM access_work w WHERE w.project_id=:p "
                "AND w.status IN ('queued','running','cancelling') AND ("
                "(w.kind IN ('rule_apply','rule_remove') AND w.rule_id=:r) OR "
                "(w.kind='input_approve' AND w.payload->>'approval_id' IN ("
                "SELECT a.id::text FROM access_input_approvals a WHERE a.rule_id=:r))))"
            ),
            {"p": stored.project_id, "r": stored.id},
        )
    )
    return _Approvals(list(pending), list(current), settling)


def _missing(rows: list[Any], sheet: Sheet, entry: SheetRule) -> tuple[bool, bool]:
    """Which confirmations ``entry`` needs for ``sheet`` that ``rows`` lack: (sheet, records)."""
    sheet_missing = (
        entry.needs_mapping
        and sheet.mapping_id is not None
        and not any(
            row.source_kind == "mapping" and row.mapping_id == sheet.mapping_id for row in rows
        )
    )
    existing_missing = entry.needs_existing and not any(
        row.source_kind == "existing" for row in rows
    )
    return sheet_missing, existing_missing


def _to_request(sheet: Sheet, entry: SheetRule, approvals: _Approvals) -> tuple[bool, bool]:
    """Which confirmations releasing ``sheet``'s records for ``entry`` still asks for.

    While the rule is settling, its current approvals may yet release the
    records. Once it has settled, records it still holds are ones those
    approvals do not cover: added or changed after they were given, or from a
    sync they never read. Only a new confirmation releases them.
    """
    counted = approvals.pending + (approvals.current if approvals.settling else [])
    return _missing(counted, sheet, entry)


def _state(sheet: Sheet, entry: SheetRule, approvals: _Approvals) -> RuleState:
    """Whether the rule still needs someone, is being confirmed, or only has to catch up."""
    if any(_to_request(sheet, entry, approvals)):
        return "needs_confirmation"
    if _missing(approvals.pending, sheet, entry) != _missing([], sheet, entry):
        return "confirming"
    # Confirmed: the rule's pass under way releases the records.
    return "releasing"


# The sheet shows its most urgent rule's state.
_URGENCY: tuple[RuleState, ...] = ("needs_confirmation", "confirming", "releasing")


def may_confirm(session: Session, actor: Actor, stored: StoredRule) -> bool:
    try:
        require(session, stored.project_id, actor, input_needs(session, stored))
    except PermissionError:
        return False
    return True


def waiting_sources(session: Session, project_id: uuid.UUID, actor: Actor | None) -> dict[str, Any]:
    """Hidden records by sheet, in words a person can act on.

    ``actor`` is None for someone who may not change access at all; every
    sheet then says to ask an administrator.
    """
    hidden = int(
        session.scalar(text("SELECT public.lodge_access_hidden_records(:p)"), {"p": project_id})
        or 0
    )
    sheets, checking = collect_sheets(session, project_id)
    approvals: dict[uuid.UUID, _Approvals] = {}
    allowed: dict[uuid.UUID, bool] = {}
    listed: list[dict[str, Any]] = []
    nameable: list[Sheet] = []
    for sheet in sheets.values():
        rules: list[dict[str, Any]] = []
        for entry in sheet.rules.values():
            stored = entry.stored
            if stored.id not in approvals:
                approvals[stored.id] = _approvals(session, stored)
                allowed[stored.id] = actor is not None and may_confirm(session, actor, stored)
            rules.append(
                {
                    "id": str(stored.id),
                    "name": stored.name,
                    "records": entry.records,
                    "state": _state(sheet, entry, approvals[stored.id]),
                    "can_confirm": allowed[stored.id],
                }
            )
        waiting = [rule for rule in rules if rule["state"] == "needs_confirmation"]
        # Only someone who may confirm every rule holding the sheet's records,
        # and so could release them anyway, sees which records they are.
        if rules and all(rule["can_confirm"] for rule in rules):
            nameable.append(sheet)
        listed.append(
            {
                "key": sheet.key,
                "mapping_id": str(sheet.mapping_id) if sheet.mapping_id else None,
                "name": sheet.name,
                "makes": sheet.makes,
                "edited_in_lodge": sheet.key == "lodge",
                # Its latest automatic refresh was refused until it is confirmed.
                "updates_paused": sheet.paused,
                # Records are counted once per rule that holds them; the
                # largest is how many this sheet hides at least.
                "records": max((rule["records"] for rule in rules), default=0),
                "state": min(
                    (rule["state"] for rule in rules), key=_URGENCY.index, default="releasing"
                ),
                "can_confirm": bool(waiting) and all(rule["can_confirm"] for rule in waiting),
                "rules": sorted(rules, key=lambda rule: rule["name"]),
                # What the hidden records are, by type, largest first.
                "types": sorted(
                    (
                        {"type": name, "records": max(counts.values())}
                        for name, counts in sheet.types.items()
                    ),
                    key=lambda item: (-item["records"], item["type"]),
                ),
            }
        )
    named = named_held_records(session, project_id, nameable)
    nameable_keys = {sheet.key for sheet in nameable}
    for item in listed:
        # None: this person may not see which records are held. A list: the
        # held records, at most MAX_NAMED_PER_SHEET; ``records`` counts them all.
        item["held"] = named.get(item["key"], []) if item["key"] in nameable_keys else None
    listed.sort(
        key=lambda item: (item["state"] != "needs_confirmation", -item["records"], item["name"])
    )
    return {"hidden": hidden, "checking": checking, "sheets": listed}


def latest_revision(
    session: Session, project_id: uuid.UUID, mapping_id: uuid.UUID
) -> uuid.UUID | None:
    return session.scalar(
        text(
            "SELECT a.id FROM asset_materializations a JOIN tabular_ontology_mappings m "
            "ON m.id=:m WHERE a.project_id=:p AND a.asset_kind='datatable' "
            f"AND a.asset_id=m.datatable_id AND {mapping_revision_sql('m', 'a')} "
            "AND a.metadata_json->>'transaction_id' IS NOT NULL "
            "ORDER BY a.emitted_at DESC,a.id DESC LIMIT 1"
        ),
        {"p": project_id, "m": mapping_id},
    )


def request_in_savepoint(session: Session, action: Callable[[], object]) -> str | None:
    """Run one approval request in a savepoint; the reason it failed, or None."""
    savepoint = session.begin_nested()
    try:
        action()
    except PermissionError:
        savepoint.rollback()
        return "not_allowed"
    except RuleError as exc:
        savepoint.rollback()
        return str(getattr(exc, "detail", None) or exc).splitlines()[0][:300]
    except DBAPIError as exc:
        savepoint.rollback()
        logger.warning("An access approval request failed in the database", exc_info=True)
        return _database_reason(exc)
    savepoint.commit()
    return None


def _database_reason(exc: DBAPIError) -> str:
    """What a person may read of a database refusal.

    Lodge's own triggers explain themselves in the message they raise. Anything
    else names tables, constraints or the statement, which stays in the log.
    """
    state = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
    diagnostic = getattr(exc.orig, "diag", None)
    message = getattr(diagnostic, "message_primary", None)
    raised = state in {"23514", "P0001"} and not getattr(diagnostic, "constraint_name", None)
    return message if raised and message else "The change could not be saved. Try again."


def confirm_sheet(
    session: Session, project_id: uuid.UUID, actor: Actor, key: str
) -> dict[str, Any]:
    """Confirm one sheet for every rule waiting on it, as this person.

    Returns how many rules it asked to confirm and the names of rules this
    person may not confirm, which need an administrator who can. The caller
    commits and wakes the access worker.
    """
    sheets, _ = collect_sheets(session, project_id)
    sheet = sheets.get(key)
    if sheet is None:
        return {"confirmed": 0, "not_allowed": [], "failed": []}
    revision = (
        latest_revision(session, project_id, sheet.mapping_id)
        if sheet.mapping_id is not None
        else None
    )
    confirmed = 0
    not_allowed: list[str] = []
    failed: list[dict[str, str]] = []
    for entry in sheet.rules.values():
        stored = entry.stored
        approvals = _approvals(session, stored)
        # Only what is neither counted nor already being confirmed.
        sheet_missing, existing_missing = _to_request(sheet, entry, approvals)
        steps: list[Callable[[], object]] = []
        if sheet_missing and sheet.mapping_id is not None:
            if revision is None:
                failed.append({"rule": stored.name, "reason": "The sheet has not synced yet."})
                continue
            steps.append(
                partial(
                    approve_mapping_inputs,
                    session,
                    project_id,
                    actor,
                    stored,
                    sheet.mapping_id,
                    revision,
                )
            )
        if existing_missing:
            steps.append(partial(approve_existing_inputs, session, project_id, actor, stored))
        if not steps:
            continue
        reasons = [reason for step in steps if (reason := request_in_savepoint(session, step))]
        if "not_allowed" in reasons:
            not_allowed.append(stored.name)
        elif reasons:
            failed.append({"rule": stored.name, "reason": reasons[0]})
        else:
            confirmed += 1
    return {"confirmed": confirmed, "not_allowed": sorted(not_allowed), "failed": failed}


def held_items(
    session: Session, project_id: uuid.UUID, kind: AssetKind, ids: list[uuid.UUID]
) -> list[uuid.UUID]:
    """The given items of ``kind`` that are hidden while access is checked."""
    return list(
        session.scalars(
            text("SELECT public.lodge_access_held_items(:p, :kind, CAST(:ids AS uuid[]))"),
            {"p": project_id, "kind": kind.value, "ids": [str(item) for item in ids]},
        )
    )


__all__ = [
    "confirm_sheet",
    "held_items",
    "latest_revision",
    "may_confirm",
    "request_in_savepoint",
    "waiting_sources",
]
