"""Answer an open link's visitors for the entity types its app reads, and no others.

A publication stores the types its app reads (``modules.public_apps.read_types``).
A visitor nobody signed in, who can call the read address directly with any
arguments, is answered for those types only: a read that names another type, or
no type, is refused; a record of another type is refused as a missing one is; and
linked records of other types are left out of the answer. A read that cannot be
confined to types (a map, a network, facets) has no :class:`TypeRule` and is
refused outright, so a read added later is closed until someone decides.

Signed-in viewers are not limited here: they read as themselves. A publication
with no stored types (``read_entity_types`` is null) answers every type.
"""

from __future__ import annotations

import gzip
import json
import uuid
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel
from sqlmodel import Session, col, select

from backend.api.deps import get_session
from backend.api.ontology.entity_ref_reads import answer_refs
from backend.api.public_apps.scope import NO_STORE_HEADERS, PublicAppRequest, public_not_found
from backend.models.knowledge.entities import Entity, EntityRelationship

TYPE_NOT_RELEASED = "public_type_not_released"


@dataclass(frozen=True)
class TypeRule:
    """How one public read is confined to entity types. Names are of arguments or body fields."""

    #: The read returns nothing about records, or has its own release check.
    unconfined: bool = False
    #: Arguments that name types: each must be released.
    types: tuple[str, ...] = ()
    #: The read needs one of ``types`` or ``id_lists``: without either it covers every type.
    needs_type: bool = False
    #: The list argument filled with the released types when the visitor names none.
    fill: str | None = None
    #: Arguments that name one record: another type's is a missing record.
    ids: tuple[str, ...] = ()
    #: Body fields that list records: another type's are left out.
    id_lists: tuple[str, ...] = ()
    #: The answer is a list of entity type definitions.
    lists_definitions: bool = False


UNCONFINED = TypeRule(unconfined=True)


def not_released() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": TYPE_NOT_RELEASED,
            "message": (
                "This app's link gives out only the kinds of records the app shows. To add one, "
                'name it under "reads" in the app\'s lodge.app.json and publish again.'
            ),
        },
        headers=NO_STORE_HEADERS,
    )


def released_types(app: PublicAppRequest) -> frozenset[str] | None:
    """The types this visitor may read; ``None`` when the link does not limit them."""

    if app.is_personalized or app.scope.read_entity_types is None:
        return None
    return frozenset(app.scope.read_entity_types)


def _entity_types(session: Session, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
    wanted = list(set(ids))
    if not wanted:
        return {}
    rows = session.exec(select(Entity.id, Entity.entity_type).where(col(Entity.id).in_(wanted)))
    return {entity_id: entity_type for entity_id, entity_type in rows.all()}


def _withheld_ids(
    app: PublicAppRequest,
    released: frozenset[str],
    project: uuid.UUID,
    ids: Iterable[uuid.UUID],
) -> set[uuid.UUID]:
    """The ids that name, or were merged into, a record of a type the link does not give out."""

    wanted = list(dict.fromkeys(ids))
    if not wanted:
        return set()
    with get_session() as session:
        answers = answer_refs(
            session,
            project_id=project,
            tenant_id=app.scope.tenant_id,
            entity_ids=wanted,
            listed=False,
        )
        named = {
            answer.requested_id: {answer.requested_id, answer.entity_id or answer.requested_id}
            for answer in answers
        }
        types = _entity_types(session, (one for group in named.values() for one in group))
    return {
        entity_id
        for entity_id in wanted
        if any(types.get(one) not in (None, *released) for one in named[entity_id])
    }


def check_records(
    app: PublicAppRequest,
    project: uuid.UUID,
    *,
    entity_ids: Iterable[uuid.UUID] = (),
    relationship_ids: Iterable[uuid.UUID] = (),
) -> None:
    """Refuse, as missing, a read naming a record or link the visitor's link does not give out.

    Runs inside the publication's read scope.
    """

    released = released_types(app)
    if released is None:
        return
    ids = list(entity_ids)
    links = list(relationship_ids)
    if links:
        with get_session() as session:
            for start, end in session.exec(
                select(EntityRelationship.from_entity_id, EntityRelationship.to_entity_id).where(
                    col(EntityRelationship.id).in_(links)
                )
            ).all():
                ids += [start, end]
    if _withheld_ids(app, released, project, ids):
        raise public_not_found()


def _containers(call: Mapping[str, Any]) -> Iterator[tuple[str | None, Any]]:
    """The call itself, then each request body and the models directly inside it."""

    yield None, call
    for name, value in call.items():
        if isinstance(value, BaseModel):
            yield name, value
            for inner in type(value).model_fields:
                if isinstance(nested := getattr(value, inner), BaseModel):
                    yield None, nested


def _argument(container: Any, name: str) -> Any:
    if isinstance(container, Mapping):
        return container.get(name)
    return getattr(container, name, None)


def _quiet_request(request: Request) -> Request:
    """``request`` without the headers that let a handler answer with 304 or compressed bytes.

    Its answer is rewritten here, so it has to arrive whole; the public response
    compares the visitor's own validator with what the visitor is really sent.
    """

    headers = [
        (name, value)
        for name, value in request.scope.get("headers", [])
        if name.lower() not in (b"if-none-match", b"accept-encoding")
    ]
    return Request({**request.scope, "headers": headers}, request.receive)


def _links(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        if "from_entity_id" in value and "to_entity_id" in value:
            yield value
        for key, inner in value.items():
            if key != "properties":
                yield from _links(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _links(inner)


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


@dataclass
class TypeLimit:
    """One limited request: checks its call, then what the handler answered."""

    app: PublicAppRequest
    rule: TypeRule
    released: frozenset[str]
    project: uuid.UUID
    #: Listed ids left out of the call, and every id in the order it was asked.
    _left_out: set[uuid.UUID] = field(default_factory=set)
    _asked: list[uuid.UUID] = field(default_factory=list)

    def admit(self, call: dict[str, Any]) -> None:
        """Refuse ``call``, or narrow it in place to the released types."""

        rule = self.rule
        named: list[str] = []
        listed: list[uuid.UUID] = []
        for container_name, container in list(_containers(call)):
            for argument in rule.types:
                value = _argument(container, argument)
                named += [value] if isinstance(value, str) else list(value or ())
            for argument in rule.ids:
                value = _argument(container, argument)
                if value is not None and _withheld_ids(
                    self.app, self.released, self.project, [value]
                ):
                    raise public_not_found()
            if container_name is None:
                continue
            for argument in rule.id_lists:
                ids = _argument(container, argument)
                if not ids:
                    continue
                listed += ids
                withheld = _withheld_ids(self.app, self.released, self.project, ids)
                if not withheld:
                    continue
                kept = [one for one in ids if one not in withheld]
                if not kept:
                    # An empty list would select everything, or nothing the visitor asked for.
                    raise public_not_found()
                self._left_out |= withheld
                container = container.model_copy(update={argument: kept})
                call[container_name] = container
        self._asked = listed
        if any(name not in self.released for name in named):
            raise not_released()
        if rule.fill is not None and not named:
            if not self.released:
                raise not_released()
            call[rule.fill] = sorted(self.released)
        elif rule.needs_type and not named and not listed:
            raise not_released()
        if call.get("related_prop") and not call.get("related_entity_type"):
            # A condition on a linked record would answer questions about any type.
            raise not_released()
        if isinstance(call.get("request"), Request):
            call["request"] = _quiet_request(call["request"])

    def _withheld(self, row: Any, ends: Mapping[uuid.UUID, str], defines_types: bool) -> bool:
        if not isinstance(row, dict):
            return False
        names = [row.get("entity_type")]
        names += [
            brief.get("entity_type")
            for brief in (row.get("from_entity"), row.get("to_entity"))
            if isinstance(brief, dict)
        ]
        names += [
            row[key]
            for key in ("from_entity_type", "to_entity_type")
            if row.get(key) not in (None, "*")
        ]
        if "from_entity_id" in row and "to_entity_id" in row:
            names += [
                ends.get(end)
                for key in ("from_entity_id", "to_entity_id")
                if (end := _uuid(row[key])) is not None
            ]
        if defines_types and "name" in row:
            names.append(row["name"])
        return any(isinstance(name, str) and name not in self.released for name in names)

    def _released(self, value: Any, ends: Mapping[uuid.UUID, str], key: str | None) -> Any:
        if isinstance(value, dict):
            return {
                name: inner if name == "properties" else self._released(inner, ends, name)
                for name, inner in value.items()
            }
        if isinstance(value, list):
            defines_types = key in ("entity_types", "object_types")
            return [
                self._released(row, ends, None)
                for row in value
                if not self._withheld(row, ends, defines_types)
            ]
        return value

    def result(self, answer: Any) -> Any:
        """The handler's ``answer`` without records, links or definitions of other types.

        Runs inside the publication's read scope, before the answer is cached.
        """

        if self.rule.unconfined:
            return answer
        if isinstance(answer, Response):
            raw = getattr(answer, "body", None)
            if answer.status_code != 200 or not isinstance(raw, (bytes, bytearray, memoryview)):
                return answer
            if answer.media_type is not None and "json" not in answer.media_type:
                return answer  # The picture of a record admitted by id.
            body = bytes(raw)
            if answer.headers.get("content-encoding") == "gzip":
                body = gzip.decompress(body)
            return Response(
                content=json.dumps(
                    self._confined(json.loads(body)), ensure_ascii=False, separators=(",", ":")
                ).encode(),
                media_type="application/json",
            )
        if isinstance(answer, BaseModel) or (
            isinstance(answer, list) and any(isinstance(row, BaseModel) for row in answer)
        ):
            answer = jsonable_encoder(answer)
        return self._confined(answer)

    def _confined(self, answer: Any) -> Any:
        ids = {
            end
            for link in _links(answer)
            for name in ("from_entity_id", "to_entity_id")
            if (end := _uuid(link[name])) is not None
        }
        ends: dict[uuid.UUID, str] = {}
        if ids:
            with get_session() as session:
                ends = _entity_types(session, ids)
        if self._withheld(answer, ends, False):
            raise public_not_found()
        # The list of type definitions is the whole answer of one read.
        confined = self._released(
            answer, ends, "entity_types" if self.rule.lists_definitions else None
        )
        if self._left_out and isinstance(confined, dict) and isinstance(confined.get("refs"), list):
            refs = {str(ref.get("requested_id")): ref for ref in confined["refs"]}
            confined["refs"] = [
                refs.get(str(one), {"requested_id": str(one), "status": "not_found"})
                for one in dict.fromkeys(self._asked)
            ]
        return confined


def type_limit(
    app: PublicAppRequest, rule: TypeRule | None, project: uuid.UUID
) -> TypeLimit | None:
    """The limit on this request; ``None`` when its reader is not limited to types.

    Refuses a read that has no rule: it cannot be confined to types.
    """

    released = released_types(app)
    if released is None:
        return None
    if rule is None:
        raise not_released()
    return TypeLimit(app, rule, released, project)


__all__ = [
    "TYPE_NOT_RELEASED",
    "UNCONFINED",
    "TypeLimit",
    "TypeRule",
    "check_records",
    "not_released",
    "released_types",
    "type_limit",
]
