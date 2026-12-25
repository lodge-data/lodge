"""Spot checks of a drafted change: one person's records, or one record's people.

They read the "after" picture the preview stored, so a check costs no record
scan and needs no lock. Every answer carries the one-line reason, and whether
the change flips it, so a reviewer can confirm the preview person by person.

A finished preview never changes, so its parsed picture is kept for the next
check of the same change. Reviewers click through many people in a row.
"""

from __future__ import annotations

import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.access_changes.model import AccessModel

CACHED_PREVIEWS = 8


@dataclass(frozen=True)
class PreviewIndex:
    model: AccessModel
    # person ref -> (records gained, records lost)
    flips: dict[str, tuple[frozenset[str], frozenset[str]]]

    @classmethod
    def from_result(cls, result: dict[str, Any]) -> PreviewIndex:
        flips = {
            person["ref"]: (
                frozenset(rid for group in person["groups"].values() for rid in group["gained"]),
                frozenset(rid for group in person["groups"].values() for rid in group["lost"]),
            )
            for person in result.get("people", [])
        }
        return cls(AccessModel.from_json(result["after"]), flips)

    def change(self, ref: str, rid: str) -> str | None:
        gained, lost = self.flips.get(ref, (frozenset(), frozenset()))
        if rid in gained:
            return "gains"
        if rid in lost:
            return "loses"
        return None


_cache: OrderedDict[uuid.UUID, PreviewIndex] = OrderedDict()
_cache_lock = threading.Lock()


def load_preview(session: Session, project_id: uuid.UUID, job_id: uuid.UUID) -> PreviewIndex | None:
    """The finished preview's picture, or None while it is not ready."""
    with _cache_lock:
        if job_id in _cache:
            _cache.move_to_end(job_id)
            return _cache[job_id]
    row = session.execute(
        text(
            "SELECT result FROM access_work WHERE id = :id AND project_id = :project "
            "AND kind = 'rule_preview' AND status = 'succeeded' AND result ? 'after'"
        ),
        {"id": job_id, "project": project_id},
    ).scalar_one_or_none()
    if row is None:
        return None
    index = PreviewIndex.from_result(row)
    with _cache_lock:
        _cache[job_id] = index
        while len(_cache) > CACHED_PREVIEWS:
            _cache.popitem(last=False)
    return index


def _order(item: dict[str, Any]) -> tuple[bool, bool, str]:
    return (item["change"] is None, not item["can_open"], item["name"].casefold())


def person_check(
    preview: PreviewIndex, ref: str, *, limit: int, offset: int
) -> dict[str, Any] | None:
    """Every record this person would see or not see, changes first.

    Whether each record opens is one test per distinct requirement. The reason
    sentence is written only for the page returned.
    """
    model = preview.model
    person = model.people.get(ref)
    if person is None:
        return None
    held = person.grants()
    opens = [held.permits(requirement) for requirement in model.requirements]
    rows = [
        {
            "id": rid,
            "name": name,
            "group": group,
            "can_open": index is None or opens[index],
            "change": preview.change(ref, rid),
        }
        for rid, (name, group, index) in model.records.items()
    ]
    rows.sort(key=_order)
    page = rows[offset : offset + limit]
    for row in page:
        row["reason"] = model.explain(ref, str(row["id"]))[1]
    return {
        "person": {
            "ref": ref,
            "name": person.name,
            "email": person.email,
            "role": person.role,
            "administrator": person.administrator,
        },
        "total": len(rows),
        "records": page,
    }


def record_check(preview: PreviewIndex, record_id: str) -> dict[str, Any] | None:
    """Every person and whether they would see this record, with why."""
    model = preview.model
    if record_id not in model.records:
        return None
    name, group, _ = model.records[record_id]
    people = []
    for ref, person in model.people.items():
        can_open, reason = model.explain(ref, record_id)
        people.append(
            {
                "ref": ref,
                "name": person.name,
                "role": person.role,
                "can_open": can_open,
                "change": preview.change(ref, record_id),
                "reason": reason,
            }
        )
    people.sort(key=_order)
    return {"record": {"id": record_id, "name": name, "group": group}, "people": people}
