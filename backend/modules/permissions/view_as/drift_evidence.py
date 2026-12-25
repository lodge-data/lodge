"""What changed an access input since a persona's access was accepted, read from what Lodge keeps.

Access only moves when a rule, a person's grants, or a record's links or
values change. Each of those leaves a trace somewhere different:

* ended links, archived records, replaced requirements and removed grants are
  kept in ``lodge_private.access_change_evidence`` by database triggers, at the
  moment Lodge saw them end (migration 0961);
* links and grants that exist now carry when they were made;
* edits of a rule or of the persona itself are in the audit log;
* values a rule reads keep one provenance row per writer;
* a sheet somebody confirmed names every record it let through.

Links the rules follow through other records are read by ``drift_paths``.

This module only reads. ``drift_causes`` decides which of these moved access.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import cached_property
from typing import TYPE_CHECKING, Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.access_changes.model import requirement_from_tuple
from backend.modules.permissions.data_access.dimension_names import key_in_project
from backend.modules.permissions.data_access.record_keys import record_keys
from backend.modules.permissions.data_access.record_source import _has_column, table_of
from backend.modules.permissions.data_access.tuples import AccessRequirements

if TYPE_CHECKING:
    from backend.modules.permissions.view_as.drift_paths import FollowedLinks

# Main's rows. Links and values are layered: a member branch's rows are Main's
# too. Evidence copies the branch label of the input that ended, so it reads
# the same way as the links it records.
_LINK_MAIN = main_owned_sql(None, table="entity_relationships")
_VALUE_MAIN = main_owned_sql(None, table="ontology_property_provenance")


@dataclass(frozen=True)
class Evidence:
    """One ended input (from the evidence table) or one input made since (``added``)."""

    change: str
    at: datetime
    record_ids: tuple[uuid.UUID, ...] = ()
    relationship_type: str | None = None
    from_id: uuid.UUID | None = None
    to_id: uuid.UUID | None = None
    # The requirement replaced, None when the record was open; only for requirement_changed.
    before: AccessRequirements | None = None
    principal: str | None = None
    key_id: uuid.UUID | None = None
    dimension_id: uuid.UUID | None = None
    source_id: uuid.UUID | None = None
    mapping_id: uuid.UUID | None = None
    row_key: str | None = None
    actor: str | None = None
    name: str | None = None
    # When a removed grant had first been given; only for grant_removed.
    granted_at: datetime | None = None
    # A sync wrote this link again; whether that changed anything is not recorded.
    rewritten: bool = False

    def links(self, first: uuid.UUID, second: uuid.UUID) -> bool:
        return {self.from_id, self.to_id} == {first, second}


@dataclass(frozen=True)
class SourceRun:
    run_id: str
    table_id: str
    table_name: str
    mapping_name: str


@dataclass
class Found:
    """Everything recorded between ``since`` and now that can move access."""

    since: datetime
    ended: list[Evidence] = field(default_factory=list)
    added: list[Evidence] = field(default_factory=list)
    rule_edits: list[Evidence] = field(default_factory=list)
    values: list[Evidence] = field(default_factory=list)
    # Edits of who a persona stands for.
    persona_edits: list[Evidence] = field(default_factory=list)
    # Sheets confirmed since, each with the one record it let through.
    confirmed: list[Evidence] = field(default_factory=list)
    # The links the rules follow from these records, moved or not.
    followed: FollowedLinks | None = None
    runs: dict[tuple[str, str], SourceRun] = field(default_factory=dict)
    records: dict[uuid.UUID, tuple[str, str]] = field(default_factory=dict)
    actors: dict[str, str] = field(default_factory=dict)
    # When Lodge began keeping evidence; nothing before it can be found.
    recorded_from: datetime | None = None

    @property
    def unrecorded(self) -> bool:
        """Whether part of the window predates the evidence ledger."""
        return self.recorded_from is None or self.recorded_from > self.since

    @cached_property
    def ended_by_record(self) -> dict[uuid.UUID, list[Evidence]]:
        return _by_record(self.ended)

    @cached_property
    def added_by_record(self) -> dict[uuid.UUID, list[Evidence]]:
        return _by_record(self.added)

    @cached_property
    def values_by_record(self) -> dict[uuid.UUID, list[Evidence]]:
        return _by_record(self.values)

    @cached_property
    def grants_by_principal(self) -> dict[str, list[Evidence]]:
        """Grants given and removed, for each principal."""
        found: dict[str, list[Evidence]] = defaultdict(list)
        for item in (*self.ended, *self.added):
            if item.principal and item.change in ("grant_removed", "grant_added"):
                found[item.principal].append(item)
        return found

    def after(self, since: datetime, until: datetime | None = None) -> Found:
        """The same evidence, narrowed to what happened after ``since``, and by ``until``."""

        def within(items: list[Evidence]) -> list[Evidence]:
            return [
                item for item in items if item.at > since and (until is None or item.at <= until)
            ]

        ended, added = net_grants(within(self.ended), within(self.added), since)
        return Found(
            since=since,
            ended=ended,
            added=added,
            rule_edits=within(self.rule_edits),
            values=within(self.values),
            persona_edits=within(self.persona_edits),
            confirmed=within(self.confirmed),
            followed=self.followed.within(since, until) if self.followed else None,
            runs=self.runs,
            records=self.records,
            actors=self.actors,
            recorded_from=self.recorded_from,
        )

    def run_of(self, item: Evidence) -> SourceRun | None:
        if item.mapping_id is None:
            return None
        return self.runs.get((str(item.mapping_id), item.at.isoformat()))


def _by_record(items: Iterable[Evidence]) -> dict[uuid.UUID, list[Evidence]]:
    """These changes by each record they touch, in the order given."""
    found: dict[uuid.UUID, list[Evidence]] = defaultdict(list)
    for item in items:
        for record in dict.fromkeys(item.record_ids):
            found[record].append(item)
    return found


def _grant(item: Evidence) -> tuple[str | None, uuid.UUID | None, uuid.UUID | None]:
    return (item.principal, item.key_id, item.dimension_id)


def net_grants(
    ended: list[Evidence], added: list[Evidence], since: datetime
) -> tuple[list[Evidence], list[Evidence]]:
    """What a principal's grants did across the window, not each withdraw and re-grant.

    A membership or role change withdraws a person's rule grants at once and
    the refresh it queues gives back what the rules still give. A removal whose
    grant is held again ended nothing. A grant given back that was held at
    ``since`` is not new; one first given inside the window is new from then.
    """
    held = {_grant(item) for item in added if item.change == "grant_added"}
    removed: dict[tuple[str | None, uuid.UUID | None, uuid.UUID | None], list[Evidence]] = (
        defaultdict(list)
    )
    for item in ended:
        if item.change == "grant_removed":
            removed[_grant(item)].append(item)
    kept_ended = [
        item for item in ended if item.change != "grant_removed" or _grant(item) not in held
    ]
    kept_added: list[Evidence] = []
    for item in added:
        earlier = removed.get(_grant(item), []) if item.change == "grant_added" else []
        if not earlier:
            kept_added.append(item)
            continue
        first = [removal.granted_at for removal in earlier]
        if any(moment is None or moment <= since for moment in first):
            continue
        kept_added.append(replace(item, at=min(moment for moment in first if moment)))
    return kept_ended, kept_added


def as_utc(moment: datetime) -> datetime:
    """Run and value times are stored without a zone, in UTC; every other time carries one."""
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _uuid(value: Any) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except ValueError:
        return None


def _moment(value: Any) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(str(value))


def _requirement(value: Any) -> AccessRequirements | None:
    if not value:
        return None
    return requirement_from_tuple(value.get("scopes") or [], value.get("markings") or [])


def recording_started(session: Session) -> datetime | None:
    """When the evidence ledger began (migration 0961)."""
    return session.execute(
        text("SELECT started_at FROM lodge_private.access_change_evidence_start")
    ).scalar()


def ended_inputs(
    session: Session,
    project_id: uuid.UUID,
    since: datetime,
    record_ids: Iterable[uuid.UUID],
    principals: Iterable[str],
    change: str | None = None,
) -> list[Evidence]:
    """Inputs that ended on Main after ``since`` touching these records or principals.

    Only one kind of change when ``change`` is given.
    """
    ids = sorted({str(value) for value in record_ids})
    refs = sorted(set(principals))
    if not ids and not refs:
        return []
    rows = session.execute(
        text(
            "SELECT change, observed_at, record_ids, relationship_type, from_id, to_id, "
            "before_requirement, principal, key_id, dimension_id, source_id, "
            "source, actor FROM lodge_private.access_change_evidence "
            f"WHERE project_id = :p AND {_LINK_MAIN} AND observed_at > :since "
            "AND (record_ids && CAST(:ids AS uuid[]) OR principal = ANY(CAST(:refs AS text[]))) "
            "AND (CAST(:change AS text) IS NULL OR change = :change) "
            "ORDER BY observed_at, id"
        ),
        {"p": project_id, "since": since, "ids": ids, "refs": refs, "change": change},
    ).all()
    found = []
    for row in rows:
        source = row.source or {}
        found.append(
            Evidence(
                change=row.change,
                at=row.observed_at,
                record_ids=tuple(row.record_ids or ()),
                relationship_type=row.relationship_type,
                from_id=row.from_id,
                to_id=row.to_id,
                before=_requirement(row.before_requirement),
                principal=row.principal,
                key_id=row.key_id,
                dimension_id=row.dimension_id,
                source_id=row.source_id,
                mapping_id=_uuid(source.get("mapping_id")),
                row_key=source.get("row_key"),
                actor=row.actor,
                name=source.get("name"),
                granted_at=_moment(source.get("granted_at")),
            )
        )
    return _without_replaced_links(session, project_id, found)


def _without_replaced_links(
    session: Session, project_id: uuid.UUID, found: list[Evidence]
) -> list[Evidence]:
    """Drop removed links that exist again: a link rewritten under a new id never ended."""
    pairs = {(item.from_id, item.to_id) for item in found if item.change == "link_removed"}
    if not pairs:
        return found
    live = current_links(session, project_id, {value for pair in pairs for value in pair if value})
    standing = {(link.from_id, link.to_id, link.relationship_type) for link in live}
    return [
        item
        for item in found
        if item.change != "link_removed"
        or (item.from_id, item.to_id, item.relationship_type) not in standing
    ]


def current_links(session: Session, project_id: uuid.UUID, ids: set[uuid.UUID]) -> list[Evidence]:
    """Main's links between any two of these records, with when each was made."""
    if not ids:
        return []
    rows = session.execute(
        text(
            "SELECT from_entity_id, to_entity_id, relationship_type, "
            "greatest(created_at, updated_at) AS made_at, "
            "properties -> '_tabular' ->> 'mapping_id' AS mapping_id, "
            "properties -> '_tabular' ->> 'row_key' AS row_key "
            f"FROM ontology_relationship_edges WHERE project_id = :p AND {_LINK_MAIN} "
            "AND from_entity_id = ANY(CAST(:ids AS uuid[])) "
            "AND to_entity_id = ANY(CAST(:ids AS uuid[])) "
            "AND (valid_to IS NULL OR valid_to >= now())"
        ),
        {"p": project_id, "ids": sorted(str(value) for value in ids)},
    ).all()
    return [
        Evidence(
            change="link_added",
            at=row.made_at,
            record_ids=(row.from_entity_id, row.to_entity_id),
            relationship_type=row.relationship_type,
            from_id=row.from_entity_id,
            to_id=row.to_entity_id,
            mapping_id=_uuid(row.mapping_id),
            row_key=row.row_key,
        )
        for row in rows
    ]


def records_made(
    session: Session, project_id: uuid.UUID, ids: set[uuid.UUID], since: datetime
) -> list[Evidence]:
    """Records among ``ids`` created after ``since``, with the sheet that made them."""
    if not ids:
        return []
    rows = session.execute(
        text(
            "SELECT id, created_at, source_mapping_id, canonical_name FROM entities "
            "WHERE project_id = :p AND id = ANY(CAST(:ids AS uuid[])) AND created_at > :since"
        ),
        {"p": project_id, "ids": sorted(str(value) for value in ids), "since": since},
    ).all()
    return [
        Evidence(
            change="record_added",
            at=row.created_at,
            record_ids=(row.id,),
            mapping_id=row.source_mapping_id,
            name=row.canonical_name,
        )
        for row in rows
    ]


def new_records(
    session: Session, project_id: uuid.UUID, kinds: dict[str, set[uuid.UUID]], since: datetime
) -> list[Evidence]:
    """Records of any kind created after ``since``, with the sheet that made each, when known."""
    made = records_made(session, project_id, kinds.get(AssetKind.ENTITY.value, set()), since)
    for kind, ids in kinds.items():
        table = table_of(AssetKind(kind))
        if kind == AssetKind.ENTITY.value or not _has_column(session, table, "created_at"):
            continue
        made += [
            Evidence(change="record_added", at=as_utc(row.created_at), record_ids=(row.id,))
            for row in session.execute(
                text(
                    f"SELECT id, created_at FROM {table} WHERE project_id = :p "
                    "AND id = ANY(CAST(:ids AS uuid[])) AND created_at > :since"
                ),
                {"p": project_id, "ids": sorted(str(value) for value in ids), "since": since},
            ).all()
        ]
    return made


def inputs_confirmed(
    session: Session, project_id: uuid.UUID, ids: set[uuid.UUID], since: datetime
) -> list[Evidence]:
    """Confirmations a person completed after ``since`` that first let these records through.

    A rule's new version can take over earlier confirmations; the records keep
    when they were verified, so those are not confirmed anew.
    """
    if not ids:
        return []
    rows = session.execute(
        text(
            "SELECT e.target_id, a.completed_at, a.mapping_id, a.rule_id, a.actor_id "
            "FROM lodge_private.access_input_evidence e JOIN access_input_approvals a "
            "ON a.id = e.approval_id AND a.project_id = e.project_id "
            "WHERE e.project_id = :p AND e.target_id = ANY(CAST(:ids AS uuid[])) "
            "AND a.source_kind IN ('mapping', 'existing') "
            "AND a.completed_at > :since AND e.verified_at > :since ORDER BY a.completed_at"
        ),
        {"p": project_id, "ids": sorted(str(value) for value in ids), "since": since},
    ).all()
    return [
        Evidence(
            change="input_confirmed",
            at=row.completed_at,
            record_ids=(row.target_id,),
            mapping_id=row.mapping_id,
            source_id=row.rule_id,
            actor=f"user:{row.actor_id}",
        )
        for row in rows
    ]


# Principal refs are 'kind:id'. Matching the two columns, not their
# concatenation, keeps the lookup on the (project, kind, id) indexes.
_PRINCIPAL_IN = (
    "(principal_kind, principal_id) IN (SELECT * FROM unnest("
    "CAST(:principal_kinds AS text[]), CAST(:principal_ids AS text[])))"
)


def _principal_params(refs: Iterable[str]) -> dict[str, list[str]]:
    pairs = sorted(ref.partition(":") for ref in set(refs))
    return {
        "principal_kinds": [kind for kind, _, _ in pairs],
        "principal_ids": [identity for _, _, identity in pairs],
    }


def grants_made(
    session: Session, project_id: uuid.UUID, principals: set[str], since: datetime
) -> list[Evidence]:
    """Grants these principals were given after ``since``."""
    if not principals:
        return []
    rows = session.execute(
        text(
            "SELECT principal_kind || ':' || principal_id AS principal, key_id, dimension_id, "
            "source_id, created_at FROM access_principal_grants WHERE project_id = :p "
            f"AND created_at > :since AND {_PRINCIPAL_IN}"
        ),
        {"p": project_id, "since": since, **_principal_params(principals)},
    ).all()
    return [
        Evidence(
            change="grant_added",
            at=row.created_at,
            principal=row.principal,
            key_id=row.key_id,
            dimension_id=row.dimension_id,
            source_id=row.source_id,
        )
        for row in rows
    ]


def rule_edits(session: Session, project_id: uuid.UUID, since: datetime) -> list[Evidence]:
    """Access rules created, edited or deleted after ``since``, from the audit log."""
    rows = session.execute(
        text(
            "SELECT event_type, created_at, target_id, actor_user_id, actor_email "
            "FROM audit_log WHERE event_type IN "
            "('access.rule.created', 'access.rule.updated', 'access.rule.deleted') "
            "AND created_at > :since AND details ->> 'project_id' = :p ORDER BY created_at"
        ),
        {"p": str(project_id), "since": since},
    ).all()
    return [
        Evidence(
            change=row.event_type.rsplit(".", 1)[-1],
            at=row.created_at,
            source_id=_uuid(row.target_id),
            actor=f"user:{row.actor_user_id}" if row.actor_user_id else None,
            name=row.actor_email,
        )
        for row in rows
    ]


def persona_edits(session: Session, project_id: uuid.UUID, since: datetime) -> list[Evidence]:
    """Personas made to stand for somebody else after ``since``.

    An edit records who the persona stands for from then on, so one that says
    the same as the edit before it only renamed it. The first edit on record is
    kept: nothing says what it changed.
    """
    rows = session.execute(
        text(
            "SELECT * FROM (SELECT event_type, created_at, target_id, actor_user_id, "
            "actor_email, CAST(details AS jsonb) - 'name' AS stands_for, "
            "lag(CAST(details AS jsonb) - 'name') "
            "OVER (PARTITION BY target_id ORDER BY created_at) AS stood_for FROM audit_log "
            "WHERE event_type IN ('access.persona.created', 'access.persona.updated') "
            "AND details ->> 'project_id' = :p) edits "
            "WHERE event_type = 'access.persona.updated' AND created_at > :since "
            "AND stands_for IS DISTINCT FROM stood_for ORDER BY created_at"
        ),
        {"p": str(project_id), "since": since},
    ).all()
    return [
        Evidence(
            change="persona_edited",
            at=row.created_at,
            source_id=_uuid(row.target_id),
            actor=f"user:{row.actor_user_id}" if row.actor_user_id else None,
            name=row.actor_email,
        )
        for row in rows
    ]


def values_written(
    session: Session,
    project_id: uuid.UUID,
    record_ids: set[uuid.UUID],
    fields: set[str],
    since: datetime,
) -> list[Evidence]:
    """Values given after ``since`` to the fields a rule reads, on these records.

    A sync refreshes the evidence of every value it holds on every run, changed
    or not, so its ``updated_at`` says only that it ran. ``value_changed_at``
    says when the value itself last changed; NULL means not since it was first
    given. A value a person or an action wrote is a change each time.
    """
    if not record_ids or not fields:
        return []
    rows = session.execute(
        text(
            "SELECT * FROM (SELECT entity_id, property_name, mapping_id, "
            "CASE WHEN mapping_id IS NULL THEN updated_at "
            "ELSE coalesce(value_changed_at, created_at) END AS given_at FROM "
            f"ontology_property_provenance WHERE project_id = :p AND {_VALUE_MAIN} "
            "AND entity_id = ANY(CAST(:ids AS uuid[])) AND property_name = ANY(:fields) "
            "AND updated_at > :since) written WHERE given_at > :since"
        ),
        {
            "p": project_id,
            "ids": sorted(str(value) for value in record_ids),
            "fields": sorted(fields),
            "since": since,
        },
    ).all()
    return [
        Evidence(
            change="value_changed",
            at=as_utc(row.given_at),
            record_ids=(row.entity_id,),
            mapping_id=row.mapping_id,
            name=row.property_name,
        )
        for row in rows
    ]


def linked_entities(
    session: Session,
    project_id: uuid.UUID,
    own: dict[str, set[uuid.UUID]],
    real: set[str],
) -> dict[str, set[uuid.UUID]]:
    """Each principal's linked records: a persona's own, plus those a real person is linked to."""
    found: dict[str, set[uuid.UUID]] = defaultdict(set)
    for ref, entities in own.items():
        found[ref].update(entities)
    if real:
        for ref, entity in session.execute(
            text(
                "SELECT principal_kind || ':' || principal_id, entity_id "
                f"FROM access_principal_links WHERE project_id = :p AND {_PRINCIPAL_IN}"
            ),
            {"p": project_id, **_principal_params(real)},
        ).all():
            found[ref].add(entity)
    return dict(found)


def key_records(
    session: Session, project_id: uuid.UUID, keys: set[uuid.UUID]
) -> tuple[dict[uuid.UUID, uuid.UUID], dict[uuid.UUID, str]]:
    """The record each record-id key stands for, and every key's stored value.

    A key may come from a dimension another project shares, so keys are
    matched by what this project may name, not by the project they were made in.
    """
    if not keys:
        return {}, {}
    rows = session.execute(
        text(
            "SELECT id, value, name FROM access_keys WHERE id = ANY(CAST(:ids AS uuid[])) "
            f"AND {key_in_project('id', ':p')}"
        ),
        {"p": project_id, "ids": sorted(str(key) for key in keys)},
    ).all()
    labelled = record_keys(session, project_id, ((row[0], row[1], row[2]) for row in rows))
    return (
        {key: value.record_id for key, value in labelled.items()},
        {row[0]: row[1] for row in rows},
    )


__all__ = [
    "Evidence",
    "Found",
    "SourceRun",
    "as_utc",
    "current_links",
    "ended_inputs",
    "grants_made",
    "inputs_confirmed",
    "key_records",
    "linked_entities",
    "new_records",
    "persona_edits",
    "records_made",
    "rule_edits",
    "values_written",
]
