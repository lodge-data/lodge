"""Load the complete records rules read, and follow relationships between them.

Rules see a record as the JSON of its row (entities and relationships include
their ``properties``), so a field path names a column and then a key inside it.
Traversal resolves inherited records and working copies in each root's branch.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.core.project_branches.contract import UNBRANCHED_PLANE_TABLES
from backend.modules.assets.registry import get_kind
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
)
from backend.modules.permissions.data_access.evaluation import Record
from backend.modules.permissions.data_access.rules import FieldPredicate, RelationshipStep

if TYPE_CHECKING:
    from backend.modules.permissions.data_access.bundled_relationships import BundleCursor

HIDDEN_COLUMNS = ("own_access_tuple_id", "access_tuple_id")
_ID_CHUNK = 2000


def table_of(kind: AssetKind) -> str:
    return get_kind(kind).table_name


def _has_column(session: Session, table: str, column: str) -> bool:
    return bool(
        session.execute(
            text(
                "SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name = :table AND column_name = :column"
            ),
            {"table": table, "column": column},
        ).scalar()
    )


# Fields a loaded record carries beyond its row: every kind (``_row_json``), and
# entities and relationships (``_row_json``; ``_access_identifiers`` from
# ``identifier_facts.with_identifier_facts``). Keep in step with those loaders.
_ADDED_FIELDS = frozenset({"asset_kind", "_access_logical_id"})
_ADDED_BY_KIND = {
    AssetKind.ENTITY: frozenset({"properties", "context_summary", "_access_identifiers"}),
    AssetKind.RELATIONSHIP: frozenset({"properties", "source_mapping_ids"}),
}


def record_fields(session: Session, kind: AssetKind) -> frozenset[str]:
    """The top-level fields a rule can read on a loaded record of this kind."""
    columns = session.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :table"
        ),
        {"table": table_of(kind)},
    ).scalars()
    return (
        (frozenset(columns) - frozenset(HIDDEN_COLUMNS))
        | _ADDED_FIELDS
        | _ADDED_BY_KIND.get(kind, frozenset())
    )


def nests_properties(kind: AssetKind) -> bool:
    """Whether a record of this kind carries its own values under ``properties``."""
    return "properties" in _ADDED_BY_KIND.get(kind, frozenset())


_JOIN_PROJECTOR_PREFIX = f"{TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY}:"


def _relationship_sheets(alias: str) -> str:
    """The mappings whose sheet join asserts this relationship now.

    A relationship row records no mapping. Each sheet join writes a
    contribution under ``tabular_relationship_projector_id(mapping)`` from a
    projection run stamped with that mapping, and only the sheet's own runs
    carry the stamp. Hold notices use these to name the sheets whose
    confirmation releases a record.
    """
    return (
        "(SELECT coalesce(jsonb_agg(DISTINCT run.metadata_json->>'mapping_id'), "
        "'[]'::jsonb) FROM ontology_relationship_contributions c "
        "JOIN ontology_projection_runs run ON run.id=c.projection_run_id "
        f"WHERE c.relationship_id={alias}.id AND c.status='active' "
        f"AND c.projector_id='{_JOIN_PROJECTOR_PREFIX}' || "
        "(run.metadata_json->>'mapping_id'))"
    )


def _row_json(kind: AssetKind, alias: str = "t") -> str:
    hidden = " - ".join(f"'{name}'" for name in HIDDEN_COLUMNS)
    base = f"(to_jsonb({alias}) - {hidden})"
    if kind in (AssetKind.ENTITY, AssetKind.RELATIONSHIP):
        base += (
            f" || jsonb_build_object('properties', lodge_readable_properties("
            f"'{kind.value}', {alias}.id, {alias}.properties))"
        )
    if kind == AssetKind.RELATIONSHIP:
        base += f" || jsonb_build_object('source_mapping_ids', {_relationship_sheets(alias)})"
    if kind == AssetKind.ENTITY:
        base += (
            " || jsonb_build_object('context_summary',coalesce((SELECT value #>> '{}' "
            "FROM entity_restricted_properties summary WHERE summary.entity_id="
            f"{alias}.id AND summary.property_name='__lodge_context_summary__'),"
            f"{alias}.context_summary))"
        )
    return (
        base + f" || jsonb_build_object('asset_kind', '{kind.value}', '_access_logical_id', "
        f"coalesce((SELECT i.logical_asset_id FROM lodge_private.asset_access_instances i "
        f"WHERE i.project_id={alias}.project_id AND i.asset_kind='{kind.value}' "
        f"AND i.asset_id={alias}.id),{alias}.id))"
    )


def live_filter(
    session: Session, table: str, *, include_archived: bool = False, include_branches: bool = False
) -> str:
    clauses = []
    if not include_branches and _has_column(session, table, "project_branch_id"):
        clauses.append(main_owned_sql("t", table=table))
    if not include_archived and _has_column(session, table, "archived_at"):
        clauses.append("t.archived_at IS NULL")
    return "".join(f" AND {clause}" for clause in clauses)


def selected_record_ids(conditions: Sequence[FieldPredicate]) -> tuple[uuid.UUID, ...] | None:
    """Bound a positive persisted-ID selection without interpreting mutable fields."""
    positive = [
        condition
        for condition in conditions
        if condition.path == ("id",) and condition.operator in {"equals", "in"}
    ]
    if not positive:
        return None
    from backend.modules.permissions.data_access.evaluation import predicate_matches

    candidates: set[uuid.UUID] = set()
    for value in positive[0].values:
        if not isinstance(value, str):
            continue
        try:
            identifier = uuid.UUID(value)
        except ValueError:
            continue
        # Rule evaluation compares JSON strings exactly. UUID coercion must not
        # turn uppercase, braces or an unhyphenated spelling into a match.
        if str(identifier) == value:
            candidates.add(identifier)
    return tuple(
        sorted(
            identifier
            for identifier in candidates
            if all(
                predicate_matches({"id": str(identifier)}, condition)
                for condition in conditions
                if condition.path == ("id",)
            )
        )
    )


def record_page(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    *,
    after: uuid.UUID | None,
    limit: int,
    entity_types: Iterable[str] = (),
    for_update: bool = False,
    include_archived: bool = False,
    include_branches: bool = False,
    selected_ids: Sequence[uuid.UUID] | None = None,
    previous_rule: uuid.UUID | None = None,
) -> list[Record]:
    """The next `limit` Main records of `kind` in id order, after cursor `after`."""
    table = table_of(kind)
    type_column = {"entity": "entity_type", "relationship": "relationship_type"}.get(kind.value)
    types = sorted(set(entity_types))
    typed = f" AND t.{type_column} = ANY(:types)" if types and type_column else ""
    lock = " FOR UPDATE NOWAIT" if for_update else ""
    live = live_filter(
        session, table, include_archived=include_archived, include_branches=include_branches
    )
    selected = ""
    if selected_ids is not None:
        # Keep the rule's old physical effects and holds in the scan, even when
        # a new selection excludes them. Their withdrawal must not erase a
        # sibling's effect on the same logical asset.
        selected = (
            " AND t.id IN (SELECT unnest(CAST(:selected_ids AS uuid[])) "
            "UNION SELECT instance_id FROM lodge_private.classification_instance_effects "
            "WHERE project_id=:project AND rule_id=:previous_rule AND target_kind=:kind "
            "UNION SELECT coalesce(nullif(h.instance_id,"
            "'00000000-0000-0000-0000-000000000000'::uuid),i.asset_id,h.target_id) "
            "FROM lodge_private.access_record_holds h LEFT JOIN "
            "lodge_private.asset_access_instances i ON i.project_id=h.project_id "
            "AND i.asset_kind=h.target_kind AND i.logical_asset_id=h.target_id "
            "AND h.instance_id='00000000-0000-0000-0000-000000000000'::uuid "
            "WHERE h.project_id=:project AND h.rule_id=:previous_rule "
            "AND h.source_kind='rule' AND h.target_kind=:kind)"
        )
    rows = session.execute(
        text(
            f"SELECT {_row_json(kind)} FROM {table} t WHERE t.project_id = :project"
            f"{live}{typed}{selected} "
            "AND (CAST(:after AS uuid) IS NULL OR t.id > CAST(:after AS uuid)) "
            f"ORDER BY t.id LIMIT :limit{lock}"
        ),
        {
            "project": project_id,
            "after": after,
            "limit": limit,
            "types": types,
            "selected_ids": list(selected_ids) if selected_ids is not None else None,
            "previous_rule": previous_rule,
            "kind": kind.value,
        },
    )
    return [row[0] for row in rows]


def records_by_id(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    ids: Sequence[uuid.UUID],
    *,
    for_update: bool = False,
    include_archived: bool = False,
    include_branches: bool = False,
) -> list[Record]:
    """The Main records among `ids`; ids that no longer exist are simply absent."""
    table = table_of(kind)
    found: list[Record] = []
    lock = " FOR UPDATE NOWAIT" if for_update else ""
    live = live_filter(
        session, table, include_archived=include_archived, include_branches=include_branches
    )
    for start in range(0, len(ids), _ID_CHUNK):
        rows = session.execute(
            text(
                f"SELECT {_row_json(kind)} FROM {table} t WHERE t.project_id = :project "
                f"AND t.id = ANY(:ids){live} ORDER BY t.id{lock}"
            ),
            {"project": project_id, "ids": list(ids[start : start + _ID_CHUNK])},
        )
        found.extend(row[0] for row in rows)
    if kind == AssetKind.RELATIONSHIP:
        from backend.modules.permissions.data_access.bundled_relationships import (
            bundled_records_by_id,
        )

        present = {record_id(record) for record in found}
        found.extend(
            bundled_records_by_id(
                session,
                project_id,
                [identifier for identifier in ids if identifier not in present],
                namespaces="all" if include_branches else "main",
                for_update=for_update,
            )
        )
    return found


def record_pages(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    *,
    limit: int,
    entity_types: Iterable[str] = (),
    for_update: bool = False,
    include_archived: bool = False,
    include_branches: bool = False,
    selected_ids: Sequence[uuid.UUID] | None = None,
    previous_rule: uuid.UUID | None = None,
) -> Iterator[list[Record]]:
    """Every record of ``kind`` a rule scans, ``limit`` at a time.

    Relationships include bundled tabular relationships after the physical
    rows: they are records of the same kind, stored as bundle slots.
    """
    for page, _ in record_page_positions(
        session,
        project_id,
        kind,
        limit=limit,
        entity_types=entity_types,
        for_update=for_update,
        include_archived=include_archived,
        include_branches=include_branches,
        selected_ids=selected_ids,
        previous_rule=previous_rule,
    ):
        yield page


@dataclass(frozen=True)
class ScanPosition:
    """Where a resumable scan of one kind stopped.

    ``after`` is the last physical row's id. ``bundle`` is set once the scan
    reached bundled relationships, which come after every physical row.
    """

    after: uuid.UUID | None = None
    bundle: BundleCursor | None = None

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready form, for a job cursor."""
        bundle = self.bundle
        return {
            "after": str(self.after) if self.after else None,
            "bundle": (
                [str(bundle.branch_scope_id), str(bundle.bundle_id), bundle.slot]
                if bundle
                else None
            ),
        }

    @staticmethod
    def from_dict(data: Mapping[str, Any]) -> ScanPosition:
        from backend.modules.permissions.data_access.bundled_relationships import BundleCursor

        after, bundle = data.get("after"), data.get("bundle")
        return ScanPosition(
            after=uuid.UUID(after) if after else None,
            bundle=(
                BundleCursor(uuid.UUID(bundle[0]), uuid.UUID(bundle[1]), int(bundle[2]))
                if bundle
                else None
            ),
        )


def record_page_positions(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    *,
    limit: int,
    entity_types: Iterable[str] = (),
    for_update: bool = False,
    include_archived: bool = False,
    include_branches: bool = False,
    selected_ids: Sequence[uuid.UUID] | None = None,
    previous_rule: uuid.UUID | None = None,
    start: ScanPosition | None = None,
) -> Iterator[tuple[list[Record], ScanPosition]]:
    """``record_pages`` with the position after each page, resumable from ``start``."""
    start = start or ScanPosition()
    if start.bundle is None:
        after = start.after
        while page := record_page(
            session,
            project_id,
            kind,
            after=after,
            limit=limit,
            entity_types=entity_types,
            for_update=for_update,
            include_archived=include_archived,
            include_branches=include_branches,
            selected_ids=selected_ids,
            previous_rule=previous_rule,
        ):
            after = record_id(page[-1])
            yield page, ScanPosition(after=after)
    if kind != AssetKind.RELATIONSHIP:
        return
    from backend.modules.permissions.data_access.bundled_relationships import (
        bundled_record_positions,
    )

    selected = None
    if selected_ids is not None:
        selected = sorted(
            set(selected_ids)
            | set(
                session.scalars(
                    text(
                        "SELECT instance_id FROM lodge_private.classification_instance_effects "
                        "WHERE project_id=:project AND rule_id=:rule "
                        "AND target_kind='relationship' "
                        "UNION SELECT coalesce(nullif(instance_id,"
                        "'00000000-0000-0000-0000-000000000000'::uuid),target_id) "
                        "FROM lodge_private.access_record_holds WHERE project_id=:project "
                        "AND rule_id=:rule AND source_kind='rule' AND target_kind='relationship'"
                    ),
                    {"project": project_id, "rule": previous_rule},
                )
            ),
            key=str,
        )
    for page, cursor in bundled_record_positions(
        session,
        project_id,
        limit=limit,
        relationship_types=sorted(set(entity_types)),
        include_branches=include_branches,
        selected_ids=selected,
        for_update=for_update,
        start=start.bundle,
    ):
        yield page, ScanPosition(bundle=cursor)


class UntrustedAccessInput(PermissionError):
    """Classification cannot use a partial view of its authorization inputs.

    ``inputs`` are the records and edges that lacked a current review, so the
    hold can say which source someone needs to confirm. Empty when unknown.
    """

    def __init__(self, message: str, inputs: Sequence[Record] = ()) -> None:
        super().__init__(message)
        self.inputs = tuple(inputs)


# Why a record's inputs are untrusted, and the unreviewed inputs themselves.
_Blocked = tuple[str, list[Record]]


def _block(
    blocked: dict[uuid.UUID, _Blocked], origin: uuid.UUID, reason: str, inputs: Iterable[Record]
) -> None:
    """Note an unreviewed input of `origin`; the first reason stays, inputs add up."""
    blocked.setdefault(origin, (reason, []))[1].extend(inputs)


class RelatedLoader:
    """Follows one relationship step at a time, remembering every answer it loads.

    The first lookup of a step also loads it for every record in `batch`, so
    classifying a page of records costs one query per step rather than one per
    record. `warm` does the same for every step of a path at once.

    With `strict_admission`, a record whose own inputs include one that has not
    completed access review raises `UntrustedAccessInput` whenever it is asked
    for, every time. Loading a step for many records never lets one record's
    unreviewed input block another: trust is kept per record.
    """

    def __init__(
        self,
        session: Session,
        project_id: uuid.UUID,
        batch: Sequence[Record] = (),
        *,
        admit: Callable[[str, Sequence[Record]], list[Record]] | None = None,
        strict_admission: bool = False,
    ) -> None:
        self._strict_admission = strict_admission
        self._admit = admit
        self._session = session
        self._project = project_id
        self._main_members: set[str] | None = None
        self._batch = [(self._scope(record), _ref(record)) for record in batch]
        self._memo: dict[_StepKey, dict[_Ref, list[Record]]] = {}
        # Per step, the records whose inputs include an unreviewed one, why, and which.
        self._untrusted: dict[_StepKey, dict[_Ref, _Blocked]] = {}

    def _scope(self, record: Record) -> uuid.UUID | None:
        value = record.get("_access_scope_id", record.get("project_branch_id"))
        if not value or table_of(AssetKind(record["asset_kind"])) in UNBRANCHED_PLANE_TABLES:
            return None
        if self._main_members is None:
            self._main_members = {
                str(member)
                for member in self._session.scalars(
                    text(
                        "SELECT branch_id FROM project_main_members "
                        "WHERE project_id=:p AND state='member'"
                    ),
                    {"p": self._project},
                )
            }
        return None if str(value) in self._main_members else uuid.UUID(str(value))

    def warm(
        self,
        records: Sequence[Record],
        paths: Iterable[Sequence[RelationshipStep]],
        *,
        limit: int,
    ) -> None:
        """Load every step of `paths` for all of `records` at once.

        Evaluating one record at a time otherwise loads a path's later steps
        once per record. Warming never raises: a record with an unreviewed
        input is remembered and still raises when it is asked for. A step that
        reaches more than `limit` records is left for evaluation to load, under
        its own traversal budget.
        """
        for path in paths:
            current = tuple(records)
            for step in path:
                wanted = self._ensure(current, step, widen=False)
                found = {_ref(neighbor): neighbor for neighbor in self._answers(wanted, step)}
                current = tuple(found.values())
                if not current or len(current) > limit:
                    break

    def __call__(self, records: tuple[Record, ...], step: RelationshipStep) -> list[Record]:
        wanted = self._ensure(records, step, widen=True)
        if self._strict_admission:
            for scope, ref in wanted:
                untrusted = self._untrusted[_step_key(scope, step)].get(ref)
                if untrusted is not None:
                    raise UntrustedAccessInput(*untrusted)
        return self._answers(wanted, step)

    def _answers(
        self, wanted: list[tuple[uuid.UUID | None, _Ref]], step: RelationshipStep
    ) -> list[Record]:
        return [
            neighbor
            for scope, ref in wanted
            for neighbor in self._memo[_step_key(scope, step)].get(ref, [])
        ]

    def _ensure(
        self, records: Sequence[Record], step: RelationshipStep, *, widen: bool
    ) -> list[tuple[uuid.UUID | None, _Ref]]:
        """Load `step` for `records` unless it is known; `widen` adds the batch."""
        wanted = [(self._scope(record), _ref(record)) for record in records]
        for scope in dict.fromkeys(scope for scope, _ in wanted):
            key = _step_key(scope, step)
            known = self._memo.setdefault(key, {})
            untrusted = self._untrusted.setdefault(key, {})
            missing = list(
                dict.fromkeys(
                    ref for candidate, ref in wanted if candidate == scope and ref not in known
                )
            )
            if not missing:
                continue
            if widen:
                seen = set(missing)
                missing += [
                    ref
                    for candidate, ref in self._batch
                    if candidate == scope and ref not in known and ref not in seen
                ]
            with selected_branch_scope(scope):
                self._load(step, missing, known, untrusted)
            for ref in missing:
                known[ref] = [
                    {**neighbor, "_access_scope_id": str(scope) if scope else None}
                    for neighbor in known[ref]
                ]
        return wanted

    def _load(
        self,
        step: RelationshipStep,
        targets: list[_Ref],
        known: dict[_Ref, list[Record]],
        untrusted: dict[_Ref, _Blocked],
    ) -> None:
        by_kind: dict[str, list[uuid.UUID]] = {}
        for kind, identifier in targets:
            by_kind.setdefault(kind, []).append(identifier)
        for kind, identifiers in by_kind.items():
            local: dict[uuid.UUID, list[Record]] = {identifier: [] for identifier in identifiers}
            blocked: dict[uuid.UUID, _Blocked] = {}
            for start in range(0, len(identifiers), _ID_CHUNK):
                chunk = identifiers[start : start + _ID_CHUNK]
                if step.domain == "entity" and kind == "entity":
                    blocked |= self._load_entities(step, chunk, local)
                elif step.domain == "lineage":
                    blocked |= self._load_lineage(step, kind, chunk, local)
            for identifier, records in local.items():
                known[(kind, identifier)] = records
            for identifier, why in blocked.items():
                untrusted[(kind, identifier)] = why

    def _load_entities(
        self, step: RelationshipStep, ids: list[uuid.UUID], known: dict[uuid.UUID, list[Record]]
    ) -> dict[uuid.UUID, _Blocked]:
        """Admitted neighbors into `known`; returns the origins with an unreviewed input."""
        from backend.modules.permissions.data_access.branch_records import entity_relations

        pairs = entity_relations(self._session, self._project, step, ids)
        allowed_edges = {str(edge["id"]) for _, _, edge in pairs}
        allowed_records = {str(record["id"]) for _, record, _ in pairs}
        if self._admit is not None:
            allowed_edges = {
                str(edge["id"])
                for edge in self._admit("relationship", [edge for _, _, edge in pairs])
            }
            allowed_records = {
                str(record["id"])
                for record in self._admit("entity", [record for _, record, _ in pairs])
            }
        blocked: dict[uuid.UUID, _Blocked] = {}
        for origin, record, edge in pairs:
            unreviewed = [
                item
                for item, allowed in ((edge, allowed_edges), (record, allowed_records))
                if str(item["id"]) not in allowed
            ]
            if unreviewed:
                _block(
                    blocked,
                    origin,
                    "A relationship input has not completed access review",
                    unreviewed,
                )
            else:
                known[origin].append(record)
        return blocked

    def _load_lineage(
        self,
        step: RelationshipStep,
        origin_kind: str,
        ids: list[uuid.UUID],
        known: dict[uuid.UUID, list[Record]],
    ) -> dict[uuid.UUID, _Blocked]:
        """Admitted sources into `known`; returns the origins with an unreviewed input."""
        from backend.modules.permissions.data_access.branch_records import (
            effective_records,
            lineage_relations,
        )

        blocked: dict[uuid.UUID, _Blocked] = {}
        relations = lineage_relations(self._session, self._project, step, origin_kind, ids)
        admitted_edges = (
            None
            if self._admit is None
            else {
                str(edge["id"])
                for edge in self._admit("asset_edge", [edge for _, _, _, edge in relations])
            }
        )
        edges = []
        for entry in relations:
            if admitted_edges is None or str(entry[3]["id"]) in admitted_edges:
                edges.append(entry)
            else:
                _block(
                    blocked,
                    entry[0],
                    "A source relationship has not completed access review",
                    [entry[3]],
                )
        by_kind: dict[str, set[uuid.UUID]] = {}
        for _, kind, target, _ in edges:
            by_kind.setdefault(kind, set()).add(target)
        loaded: dict[tuple[str, str], Record] = {}
        unreviewed: dict[tuple[str, str], Record] = {}
        for kind, targets in by_kind.items():
            try:
                asset_kind = AssetKind(kind)
            except ValueError:
                continue
            effective = effective_records(self._session, self._project, asset_kind, sorted(targets))
            records = list(effective.values())
            if self._admit is not None:
                records = self._admit(kind, records)
            admitted_ids = {str(record["id"]) for record in records}
            for requested, record in effective.items():
                if str(record["id"]) in admitted_ids:
                    loaded[(kind, str(requested))] = record
                else:
                    unreviewed[(kind, str(requested))] = record
        for origin, kind, target, _ in edges:
            neighbor = loaded.get((kind, str(target)))
            if neighbor is not None:
                known[origin].append(neighbor)
            elif (kind, str(target)) in unreviewed:
                _block(
                    blocked,
                    origin,
                    "A source input has not completed access review",
                    [unreviewed[(kind, str(target))]],
                )
        return blocked


_Ref = tuple[str, uuid.UUID]
_StepKey = tuple[uuid.UUID | None, str, str, str]


def _ref(record: Record) -> _Ref:
    return (str(record["asset_kind"]), record_id(record))


def _step_key(scope: uuid.UUID | None, step: RelationshipStep) -> _StepKey:
    return (scope, step.domain, step.relationship_type, step.direction)


def record_id(record: Record) -> uuid.UUID:
    return uuid.UUID(str(record["id"]))


def record_name(record: Record) -> str | None:
    """The name an administrator recognizes a record by, or None when it has none.

    Each kind keeps its name in the column the asset registry names. A
    relationship's column is its type, which names no particular link, so a
    relationship has no name of its own.
    """
    kind = AssetKind(record["asset_kind"])
    if kind == AssetKind.RELATIONSHIP:
        return None
    value = record.get(get_kind(kind).name_column)
    return value if isinstance(value, str) and value.strip() else None


def describe(record: Record) -> dict[str, Any]:
    """The few fields an administrator recognizes a record by."""
    return {
        "id": str(record["id"]),
        "asset_kind": record["asset_kind"],
        "type": record.get("entity_type") or record.get("relationship_type"),
        "name": record_name(record),
    }
