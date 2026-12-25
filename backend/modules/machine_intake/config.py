"""Per-source interpretation config: which messages become which ontology facts.

A source's ``mapping_config`` is a list of *streams*. A stream selects messages
(Sparkplug device topics or JSON event topics), names the entity type they
describe, derives each entity's identity, and lists the fields that become time
series on that entity. The same document is validated at creation, stored on the
source and read on every batch, so what an operator reviews is what runs.
"""

from __future__ import annotations

import re
import string
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
SPARKPLUG_VERBS = ("NBIRTH", "NDEATH", "DBIRTH", "DDEATH", "NDATA", "DDATA")
#: Columns the intake writes itself. A field cannot reuse one.
RESERVED_COLUMNS = frozenset({"entity_key", "entity_name", "observed_at", "source_message_key"})


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SelectorSpec(_Model):
    """Which received messages feed a stream."""

    kind: Literal["sparkplug", "json"]
    # sparkplug: message types accepted. Birth and death carry lifecycle facts.
    verbs: list[str] = Field(default_factory=lambda: ["DBIRTH", "DDATA", "DDEATH"])
    # json: an MQTT topic filter (+ and # wildcards) and the event types accepted.
    # An empty event_types list accepts every event on matching topics.
    topic: str | None = Field(default=None, max_length=512)
    event_types: list[str] = Field(default_factory=list, max_length=128)
    event_type_field: str = "eventType"
    event_id_field: str = "eventId"
    timestamp_fields: list[str] = Field(default_factory=lambda: ["timestampMs", "timestamp"])

    @model_validator(mode="after")
    def _check(self) -> SelectorSpec:
        if self.kind == "sparkplug":
            unknown = sorted(set(self.verbs) - set(SPARKPLUG_VERBS))
            if unknown or not self.verbs:
                raise ValueError(f"sparkplug verbs must be a subset of {list(SPARKPLUG_VERBS)}")
        elif not self.topic:
            raise ValueError("a json selector needs a topic filter")
        return self


class FieldSpec(_Model):
    """One column of a stream: where its value comes from and how it is stored.

    ``sources`` are tried in order and the first present value wins:
    ``metric:<Sparkplug metric name>``, ``json:<dotted.path>`` or
    ``ctx:<token>`` (``group``, ``node``, ``device``, ``verb``, ``topic``,
    ``event_type``, ``event_id`` and any top-level scalar of a JSON payload).
    """

    column: str
    sources: list[str] = Field(min_length=1, max_length=8)
    type: Literal["number", "string", "boolean"] = "string"
    # Stored on the entity as a time series, with this value shown as current.
    shadow: Literal["latest", "first", "mean", "sum", "min", "max", "count"] = "latest"
    # Replaces the extracted value for a Sparkplug verb, e.g. {"DDEATH": "OFFLINE"}.
    verb_values: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> FieldSpec:
        if not _NAME_RE.fullmatch(self.column) or self.column in RESERVED_COLUMNS:
            raise ValueError(f"field column {self.column!r} is not a valid column name")
        for source in self.sources:
            prefix, _, rest = source.partition(":")
            if prefix not in ("metric", "json", "ctx") or not rest:
                raise ValueError(f"field source {source!r} must be metric:, json: or ctx:")
        if self.shadow != "latest" and self.type != "number":
            raise ValueError("only number fields may use a shadow other than latest")
        unknown = sorted(set(self.verb_values) - set(SPARKPLUG_VERBS))
        if unknown:
            raise ValueError(f"verb_values names unknown Sparkplug verbs {unknown}")
        return self


class StateDef(_Model):
    name: str
    display_name: str | None = None
    color: str | None = None
    terminal: bool = False

    @model_validator(mode="after")
    def _check(self) -> StateDef:
        if not _NAME_RE.fullmatch(self.name):
            raise ValueError(f"state {self.name!r} must be lowercase snake_case")
        return self


class StateSpec(_Model):
    """Drives the entity's lifecycle state from one field.

    A value absent from ``map`` leaves the state unchanged: a machine that
    reports a cycle count does not move out of ``running``.
    """

    field: str
    initial: str
    states: list[StateDef] = Field(min_length=1, max_length=64)
    map: dict[str, str] = Field(min_length=1, max_length=64)
    context_fields: list[str] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def _check(self) -> StateSpec:
        names = {state.name for state in self.states}
        if len(names) != len(self.states):
            raise ValueError("state names must be unique")
        if self.initial not in names:
            raise ValueError("initial state is not declared")
        missing = sorted(set(self.map.values()) - names)
        if missing:
            raise ValueError(f"state map targets undeclared states {missing}")
        return self


class RelationshipSpec(_Model):
    """An edge from this stream's entity to the entity named by a field.

    The named entity is looked up by identity in ``target_stream`` first, then in each of
    ``fallback_streams`` in order, and the first stream that holds it wins. A part's station
    is a machine when the id is a machine and a location otherwise, with no duplicate identity.
    """

    relationship_type: str
    field: str
    target_stream: str
    fallback_streams: list[str] = Field(default_factory=list, max_length=8)
    display_name: str | None = None

    @model_validator(mode="after")
    def _check(self) -> RelationshipSpec:
        if not _NAME_RE.fullmatch(self.relationship_type):
            raise ValueError(f"relationship type {self.relationship_type!r} must be snake_case")
        return self


class StreamSpec(_Model):
    name: str
    entity_type: str
    display_name: str
    description: str = ""
    # Python format template over the message context, e.g. "{device}".
    identity: str
    # Further identity templates. Each one that renders also gets a row from the same message,
    # with this stream's field values, so one message can touch several entities of one type
    # (a move touches both its origin and its destination).
    extra_identities: list[str] = Field(default_factory=list, max_length=4)
    # Streams whose entities take precedence: a row whose identity is already held by an entity
    # of one of these streams is not written, so one place never exists as two entities.
    defer_identity_to: list[str] = Field(default_factory=list, max_length=8)
    name_template: str | None = None
    selectors: list[SelectorSpec] = Field(min_length=1, max_length=32)
    fields: list[FieldSpec] = Field(min_length=1, max_length=128)
    state: StateSpec | None = None
    relationships: list[RelationshipSpec] = Field(default_factory=list, max_length=16)
    icon: str | None = None
    color: str | None = None

    @model_validator(mode="after")
    def _check(self) -> StreamSpec:
        if not _NAME_RE.fullmatch(self.name) or not _NAME_RE.fullmatch(self.entity_type):
            raise ValueError("stream name and entity_type must be lowercase snake_case")
        columns = [field.column for field in self.fields]
        if len(set(columns)) != len(columns):
            raise ValueError(f"stream {self.name!r} repeats a field column")
        for template in (self.identity, self.name_template, *self.extra_identities):
            if template is not None:
                template_tokens(template)
        if not template_tokens(self.identity):
            raise ValueError("identity must reference at least one message token")
        known = set(columns)
        if self.state is not None:
            for column in (self.state.field, *self.state.context_fields):
                if column not in known:
                    raise ValueError(f"state references unknown field {column!r}")
        for rel in self.relationships:
            if rel.field not in known:
                raise ValueError(f"relationship references unknown field {rel.field!r}")
        return self


class IntakeMapping(_Model):
    version: Literal[1] = 1
    # Sparkplug groups this source may publish. Empty accepts any group.
    allowed_groups: list[str] = Field(default_factory=list, max_length=64)
    streams: list[StreamSpec] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def _check(self) -> IntakeMapping:
        names = [stream.name for stream in self.streams]
        types = [stream.entity_type for stream in self.streams]
        if len(set(names)) != len(names):
            raise ValueError("stream names must be unique")
        if len(set(types)) != len(types):
            # Identity is scoped to a stream's table, so two streams mapping one
            # entity type would create duplicate entities for the same machine.
            raise ValueError("each entity type may be described by only one stream")
        by_name = {stream.name: stream for stream in self.streams}
        for stream in self.streams:
            for rel in stream.relationships:
                names = [rel.target_stream, *rel.fallback_streams]
                if len(set(names)) != len(names):
                    raise ValueError("a relationship may name each target stream only once")
                for name in names:
                    target = by_name.get(name)
                    if target is None:
                        raise ValueError(f"relationship targets unknown stream {name!r}")
                    tokens = template_tokens(target.identity)
                    if len(tokens) != 1 or target.identity != "{" + tokens[0] + "}":
                        raise ValueError(
                            f"relationship target {target.name!r} must use a single-token identity"
                        )
            for name in stream.defer_identity_to:
                if name == stream.name or name not in by_name:
                    raise ValueError(f"stream {stream.name!r} defers to unknown stream {name!r}")
        return self


def template_tokens(template: str) -> list[str]:
    """Field names in a format template; rejects indexing, attributes and conversions."""

    tokens: list[str] = []
    try:
        parsed = list(string.Formatter().parse(template))
    except ValueError as exc:
        raise ValueError(f"template {template!r} is not valid: {exc}") from exc
    for _literal, name, spec, conversion in parsed:
        if name is None:
            continue
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or spec or conversion:
            raise ValueError(f"template {template!r} may only use plain {{token}} references")
        tokens.append(name)
    return tokens


def parse_mapping(raw: dict) -> IntakeMapping:
    """Validate a stored or submitted mapping document."""

    return IntakeMapping.model_validate(raw)


__all__ = [
    "RESERVED_COLUMNS",
    "SPARKPLUG_VERBS",
    "FieldSpec",
    "IntakeMapping",
    "RelationshipSpec",
    "SelectorSpec",
    "StateDef",
    "StateSpec",
    "StreamSpec",
    "parse_mapping",
    "template_tokens",
]
