"""Answer an entity id that no longer names a row the way it was issued (G1).

``GET /entities/{id}`` and ``POST /entities/batch`` resolve each requested id
through ``resolve_entity_refs``: a merged-away id answers with its survivor and
a hard-deleted id answers with its tombstone, never a bare 404 or a silent
omission. Every rule about what a caller may learn lives in ``answer_refs``:

* A ref built from a row or tombstone is honoured only when the caller could
  read that very entity: its record requirement (row-level security, which
  also guards the tombstone's snapshot of it), its markings, and the whole-
  record operation restrictions including ``embed`` for a public reader. A
  redirect additionally needs the survivor to be readable, and a tombstone
  names its successor only when that is readable too.
* Anything else is ``not_found``, the answer for an id that never existed.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from fastapi import HTTPException, status
from sqlmodel import Session

from backend.api.deps import verify_project_capability
from backend.api.ontology.entity_hydration import visible_entity_ids
from backend.api.ontology.entity_read_policy import enforce_entity_content_read
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import has_capability
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_refs import (
    Deleted,
    Live,
    Redirect,
    is_off_scope,
    owning_project_id,
    resolve_entity_refs,
)
from backend.modules.ontology.read_model_entities import project_tenant_id
from backend.modules.permissions.data_access.record_admission import (
    hidden_ids,
    operation_denials,
)

NOT_FOUND = "Entity not found"
#: An entity of the project that the selected branch (or Main) does not show:
#: created on another branch, or deleted in this one.
NOT_ON_BRANCH = {"code": "entity_not_on_branch", "message": "Entity is not on this branch"}
RefStatus = Literal["live", "redirect", "tombstone", "not_found"]


@dataclass(frozen=True)
class RefAnswer:
    requested_id: uuid.UUID
    status: RefStatus
    #: ``live``: the row that answers. ``redirect``: the readable survivor.
    entity_id: uuid.UUID | None = None
    reason: str | None = None
    #: A tombstone's successor, only when the caller can read it.
    successor_id: uuid.UUID | None = None
    deleted_at: datetime | None = None

    def wire(self) -> dict[str, Any]:
        entry: dict[str, Any] = {"requested_id": self.requested_id, "status": self.status}
        if self.status in ("live", "redirect"):
            entry["entity_id"] = self.requested_id if self.status == "live" else self.entity_id
        if self.status == "tombstone":
            entry.update(
                reason=self.reason, successor_id=self.successor_id, deleted_at=self.deleted_at
            )
        return entry

    def json_wire(self) -> dict[str, Any]:
        """``wire()`` as JSON: UUIDs as strings and the deletion time in ISO 8601."""

        return {
            key: str(value)
            if isinstance(value, uuid.UUID)
            else value.isoformat()
            if isinstance(value, datetime)
            else value
            for key, value in self.wire().items()
        }


def _whole_record_refused(
    session: Session, project_id: uuid.UUID, ids: list[uuid.UUID]
) -> set[uuid.UUID]:
    """Ids whose whole record an operation restriction (or ``embed``) withholds."""

    return {
        target
        for target, names in operation_denials(
            session, project_id, AssetKind.ENTITY, ids, "read"
        ).items()
        if "" in names
    }


def answer_refs(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: Sequence[uuid.UUID],
    include_all: bool = False,
    listed: bool = True,
) -> list[RefAnswer]:
    """What each requested id resolved to for this caller, in request order.

    ``listed`` answers only for entities a listing shows (the batch). Without
    it, any readable record answers, archived ones included (the single read).
    """

    unique = list(dict.fromkeys(entity_ids))
    refs = resolve_entity_refs(session, project_id=project_id, entity_ids=unique)
    redirects = {key: ref for key, ref in refs.items() if isinstance(ref, Redirect)}
    deleted = {
        key: (ref.deleted if isinstance(ref, Redirect) else ref)
        for key, ref in refs.items()
        if isinstance(ref, Deleted) or (isinstance(ref, Redirect) and ref.deleted is not None)
    }
    rows = {key: ref.entity_id for key, ref in refs.items() if isinstance(ref, Live)}
    related = {ref.survivor_id for ref in redirects.values()} | {
        tombstone.successor_id
        for tombstone in deleted.values()
        if tombstone is not None and tombstone.successor_id is not None
    }
    targets = [*rows.values(), *sorted(related - set(rows.values()), key=str)]
    if listed:
        readable = set(
            visible_entity_ids(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                entity_ids=targets,
                include_all=include_all,
            )
        )
    else:
        # A single read serves an archived entity too, so it asks only whether
        # the caller may read the record.
        readable = set(targets) - hidden_ids(session, project_id, AssetKind.ENTITY, targets, "read")
    # A redirect rests on the requested id itself being readable, by the rule a
    # live read applies: its row, or for a deleted member its tombstone.
    member_rows = [key for key in redirects if key not in deleted]
    member_ok = set(member_rows) - hidden_ids(
        session, project_id, AssetKind.ENTITY, member_rows, "read"
    )
    refused = _whole_record_refused(session, project_id, list(deleted))
    answers: list[RefAnswer] = []
    for requested in unique:
        ref = refs[requested]
        missing = RefAnswer(requested, "not_found")
        if isinstance(ref, Redirect):
            own = requested in member_ok if requested not in deleted else requested not in refused
            answers.append(
                RefAnswer(requested, "redirect", ref.survivor_id)
                if own and ref.survivor_id in readable
                else missing
            )
        elif isinstance(ref, Live):
            answers.append(
                RefAnswer(requested, "live", ref.entity_id)
                if ref.entity_id in readable
                else missing
            )
        elif isinstance(ref, Deleted) and requested not in refused:
            successor = ref.successor_id if ref.successor_id in readable else None
            answers.append(
                RefAnswer(
                    requested,
                    "tombstone",
                    reason=ref.reason,
                    successor_id=successor,
                    deleted_at=ref.deleted_at,
                )
            )
        else:
            answers.append(missing)
    return answers


def batch_ref_entries(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: Sequence[uuid.UUID],
    include_all: bool,
) -> tuple[list[dict[str, Any]], list[uuid.UUID]]:
    """One wire entry per requested id, and the row ids the response carries.

    The rows are the readable requested entities in request order, followed by
    the survivors that redirects lead to.
    """

    answers = answer_refs(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=entity_ids,
        include_all=include_all,
    )
    rows = [a.entity_id for a in answers if a.status == "live" and a.entity_id is not None]
    survivors = [a.entity_id for a in answers if a.status == "redirect" and a.entity_id]
    rows += [row for row in dict.fromkeys(survivors) if row not in set(rows)]
    return [answer.wire() for answer in answers], rows


def resolve_selected_ids(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: Sequence[uuid.UUID],
) -> list[uuid.UUID]:
    """The ids a body selects by, with merged-away ids replaced by their survivors.

    One resolver call for the whole list, in request order, without duplicates. A
    deleted id, an unreadable one and an unknown one stay as given: they match no
    row, so the read selects nothing for them. A redirect is followed only to a
    survivor the caller can read.
    """

    answers = {
        answer.requested_id: answer
        for answer in answer_refs(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_ids=entity_ids,
            listed=False,
        )
    }
    resolved: list[uuid.UUID] = []
    for entity_id in entity_ids:
        survivor = answers[entity_id].entity_id
        resolved.append(
            survivor if answers[entity_id].status == "redirect" and survivor else entity_id
        )
    return list(dict.fromkeys(resolved))


def _gone(answer: RefAnswer) -> HTTPException:
    """The 410 for a deleted id, carrying the tombstone."""

    tombstone = {key: value for key, value in answer.json_wire().items() if key != "status"}
    return HTTPException(
        status_code=status.HTTP_410_GONE,
        detail={"code": "entity_deleted", "message": "Entity was deleted", **tombstone},
    )


def _serve_tombstone(
    session: Session, answer: RefAnswer, *, project_id: uuid.UUID, user: AuthUser
) -> HTTPException:
    """The 410 for a deleted id, after the project's export and IRB gates.

    A tombstone describes a record's end (reason, successor, time), which is
    content of the project. A caller the compliance gates block gets that error,
    not the tombstone.
    """

    enforce_entity_content_read(
        session,
        project_id,
        user,
        asset_kind=AssetKind.ENTITY.value,
        asset_id=answer.requested_id,
    )
    return _gone(answer)


def _single_answer(session: Session, entity_id: uuid.UUID, project_id: uuid.UUID) -> RefAnswer:
    """What one id resolves to for this caller, an archived record included."""

    (answer,) = answer_refs(
        session,
        project_id=project_id,
        tenant_id=project_tenant_id(session, project_id),
        entity_ids=[entity_id],
        listed=False,
    )
    return answer


def raise_if_deleted(
    session: Session, *, entity_id: uuid.UUID, project_id: uuid.UUID, user: AuthUser
) -> None:
    """Answer 410 with the tombstone when ``entity_id`` was deleted, else return.

    For reads that found no row and would otherwise answer a bare 404. The caller
    has verified read on ``project_id``; the export controls run before the
    tombstone is served.
    """

    answer = _single_answer(session, entity_id, project_id)
    if answer.status == "tombstone":
        raise _serve_tombstone(session, answer, project_id=project_id, user=user)


def entity_for_get(
    session: Session,
    *,
    entity_id: uuid.UUID,
    project_id: uuid.UUID,
    user: AuthUser,
) -> tuple[Entity, bool]:
    """The entity ``GET /entities/{id}`` serves, and whether it is the survivor.

    Raises 404 for an id that names nothing readable (``NOT_ON_BRANCH`` when the
    entity exists only outside the selected scope) and 410 with the tombstone
    for a deleted one. The caller has verified read on ``project_id``.
    """

    answer = _single_answer(session, entity_id, project_id)
    if answer.status == "tombstone":
        raise _serve_tombstone(session, answer, project_id=project_id, user=user)
    entity = (
        visible_scoped_row_or_none(session, Entity, answer.entity_id)
        if answer.entity_id is not None
        else None
    )
    if entity is None or entity.project_id != project_id:
        # Only a caller who may see the project's branches learns that a record
        # exists on one; anyone else gets the answer for an unknown id.
        if has_capability(session, project_id, user, "branch.read") and is_off_scope(
            session, project_id=project_id, entity_id=entity_id
        ):
            raise HTTPException(status_code=404, detail=NOT_ON_BRANCH)
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return entity, answer.status == "redirect"


def owning_project_or_404(
    session: Session,
    entity_id: uuid.UUID,
    project_id: uuid.UUID | None,
    *,
    detail: str = NOT_FOUND,
) -> uuid.UUID:
    """The project an entity id is read in: the one named, else its row's or tombstone's."""

    owning = project_id or owning_project_id(session, entity_id)
    if owning is None:
        raise HTTPException(status_code=404, detail=detail)
    return owning


def read_entity_ref(
    session: Session,
    stack: ExitStack,
    *,
    entity_id: uuid.UUID,
    project_id: uuid.UUID | None,
    user: AuthUser,
    capability: str = "ontology.data.read",
) -> tuple[Entity, bool]:
    """The one by-id entity read: owner, capability, owner's Main, then the resolver.

    The entity is found in its owning project (``project_id``, else the project
    of its row or tombstone), which the caller must hold ``capability`` in. When
    that is not the project of the selected branch, ``stack`` holds the owner's
    Main scope for the rest of the read. A merged-away id answers with its
    survivor (second value true), a deleted id with 410 and its tombstone.
    """

    owning = owning_project_or_404(session, entity_id, project_id)
    verify_project_capability(session, owning, user, capability, detail=NOT_FOUND)
    stack.enter_context(owner_main_scope(owning, session))
    return entity_for_get(session, entity_id=entity_id, project_id=owning, user=user)


__all__ = [
    "NOT_FOUND",
    "NOT_ON_BRANCH",
    "RefAnswer",
    "answer_refs",
    "batch_ref_entries",
    "entity_for_get",
    "owning_project_or_404",
    "raise_if_deleted",
    "read_entity_ref",
    "resolve_selected_ids",
]
