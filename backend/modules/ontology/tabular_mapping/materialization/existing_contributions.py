"""Memory-bounded lookup state for prior tabular entity contributions."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from time import process_time
from typing import Any, Protocol, cast

from sqlalchemy import String, case, column, exists, func, true, values
from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from backend.core.observability.sql_operation_counter import measured_sql_rows
from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.core.ontology.branch_visibility import (
    main_owned_clause,
    owned_by_clause,
    owner_of_label,
)
from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_materialization_scratch import (
    TabularMaterializationRunEntity,
    TabularMaterializationRunKey,
)
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation, _tenant_filter
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _row_key,
    identities_by_row_key,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    add_stage_sample,
    report_progress,
    start_stage,
)

_PRIOR_KEY_PAGE_SIZE = 1_000
_ENTITY_KEY_KIND = "entity_key"


class ExistingContribution(Protocol):
    """Minimal prior-contribution state required while materializing rows."""

    @property
    def row_key(self) -> str: ...

    @property
    def id(self) -> uuid.UUID | None: ...

    @property
    def mapping_id(self) -> uuid.UUID | None: ...

    @property
    def project_branch_id(self) -> uuid.UUID | None: ...

    @property
    def entity_id(self) -> uuid.UUID | None: ...


@dataclass(frozen=True, slots=True)
class ExistingContributionRef:
    row_key: str
    entity_id: uuid.UUID | None
    id: uuid.UUID | None = None
    mapping_id: uuid.UUID | None = None
    project_branch_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class ReplacedTableLookup:
    """Tables of the mappings this one replaces, and how its rows hash to them."""

    datatable_ids: tuple[uuid.UUID, ...]
    validation: MappingValidation


def prior_in_scope(
    prior: object,
    project_branch_id: uuid.UUID | None,
    session: Session | None = None,
) -> bool:
    """Whether a prior contribution belongs to the writing scope.

    A merged branch's contributions keep its label but are Main's: a Main run
    that treated them as foreign wrote a second contribution beside each one.
    """
    label = getattr(prior, "project_branch_id", None)
    if label == project_branch_id or project_branch_id is not None:
        # A branch writes only its own rows; membership matters only on Main.
        return label == project_branch_id
    return owner_of_label(label, table="entity_tabular_contributions", session=session) is None


def contribution_id_for_scope(
    prior: object | None,
    *,
    mapping_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    session: Session | None = None,
) -> uuid.UUID:
    """Reuse physical evidence only inside its exact mapping and branch scope."""
    prior_id = getattr(prior, "id", None)
    if (
        isinstance(prior_id, uuid.UUID)
        and getattr(prior, "mapping_id", None) == mapping_id
        and prior_in_scope(prior, project_branch_id, session)
    ):
        return prior_id
    return uuid.uuid4()


def _bounded_contribution_lookup(
    base: Any, requested_keys: list[str], branch_id: uuid.UUID | None
) -> Any:
    """Probe the newest matching row per key; only fall back to Main if needed."""
    contribution = EntityTabularContribution
    keys = (
        values(column("row_key", String), name="requested_keys")
        .data([(key,) for key in requested_keys])
        .cte("requested_keys")
    )
    latest = base.where(col(contribution.row_key) == keys.c.row_key).order_by(
        col(contribution.updated_at).desc(), col(contribution.id).desc()
    )
    if branch_id is None:
        winner = latest.where(main_owned_clause(contribution)).limit(1).lateral("winner")
        return sa_select(*winner.c).select_from(keys).join(winner, true())
    branch = (
        latest.where(owned_by_clause(contribution, branch_id)).limit(1).lateral("branch_winner")
    )
    main = (
        latest.where(main_owned_clause(contribution), branch.c.id.is_(None))
        .limit(1)
        .lateral("main_winner")
    )
    return (
        sa_select(
            *[func.coalesce(branch.c[name], main.c[name]).label(name) for name in branch.c.keys()]
        )
        .select_from(keys)
        .outerjoin(branch, true())
        .outerjoin(main, true())
        .where(branch.c.id.is_not(None) | main.c.id.is_not(None))
    )


def lookup_existing_contributions(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    entity_types: set[str],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    row_keys: Iterable[str] | None = None,
    stage_timings_sec: dict[str, float] | None = None,
) -> dict[str, ExistingContribution]:
    """Return prior entity references without hydrating contribution payloads."""
    if not entity_types:
        return {}
    requested_keys = None if row_keys is None else list(dict.fromkeys(row_keys))
    if requested_keys == []:
        return {}
    stmt = (
        sa_select(
            col(EntityTabularContribution.id),
            col(EntityTabularContribution.row_key),
            col(EntityTabularContribution.entity_id),
            col(EntityTabularContribution.mapping_id),
            col(EntityTabularContribution.project_branch_id),
        )
        .join(Entity, col(Entity.id) == col(EntityTabularContribution.entity_id))
        .where(
            col(EntityTabularContribution.datatable_id) == datatable_id,
            col(EntityTabularContribution.entity_id).is_not(None),
            col(Entity.entity_type).in_(entity_types),
        )
    )
    if project_id is not None:
        stmt = stmt.where(col(EntityTabularContribution.project_id) == project_id)
    stmt = _tenant_filter(stmt, EntityTabularContribution, tenant_id)
    branch_id = current_project_branch_id()
    order_by: list[Any] = [
        col(EntityTabularContribution.row_key),
    ]
    if branch_id is not None:
        # Both Main and the selected branch are visible through the branch
        # overlay. A branch contribution is the working copy and must win
        # over a newer Main write for the same row key.
        order_by.append(
            case(
                (col(EntityTabularContribution.project_branch_id) == branch_id, 0),
                else_=1,
            )
        )
    order_by.extend(
        [
            col(EntityTabularContribution.updated_at).desc(),
            col(EntityTabularContribution.id).desc(),
        ]
    )
    if requested_keys is None:
        stmt = stmt.distinct(col(EntityTabularContribution.row_key)).order_by(*order_by)
    else:
        stmt = _bounded_contribution_lookup(stmt, requested_keys, branch_id)
    stmt = stmt.execution_options(yield_per=10_000)
    stage_started = start_stage()
    result = session.execute(stmt)
    if stage_timings_sec is not None:
        add_stage_sample(
            stage_timings_sec,
            "existing_contribution_lookup.sql_open_cursor",
            stage_started,
        )
    stage_started = start_stage()
    cpu_started = process_time()
    by_key: dict[str, ExistingContribution] = {}
    rows_read = 0
    for contribution_id, row_key, entity_id, mapping_id, project_branch_id in measured_sql_rows(
        result.partitions(10_000)
    ):
        rows_read += 1
        if entity_id is not None:
            by_key[row_key] = ExistingContributionRef(
                id=contribution_id,
                row_key=row_key,
                entity_id=entity_id,
                mapping_id=mapping_id,
                project_branch_id=project_branch_id,
            )
    if stage_timings_sec is not None:
        add_stage_sample(
            stage_timings_sec,
            "existing_contribution_lookup.stream_and_index",
            stage_started,
            cpu_started_at=cpu_started,
            items=rows_read,
        )
    return by_key


class ExistingContributionCache(dict[str, ExistingContribution]):
    """Prior contribution references bounded to the current write window."""

    def __init__(
        self,
        session: Session,
        *,
        datatable_id: uuid.UUID,
        entity_types: set[str],
        tenant_id: uuid.UUID | None,
        project_id: uuid.UUID | None = None,
        initial: dict[str, ExistingContribution] | None = None,
        release_windows: bool,
        recover_missing: Callable[[list[str]], dict[str, ExistingContribution]] | None = None,
        scratch_run_id: uuid.UUID | None = None,
        scratch_generation: uuid.UUID | None = None,
        progress_callback: ProgressCallback | None = None,
        stage_timings_sec: dict[str, float] | None = None,
        replaced_tables: ReplacedTableLookup | None = None,
    ) -> None:
        super().__init__(initial or {})
        self._session = session
        self._datatable_id = datatable_id
        self._replaced_tables = replaced_tables
        self._project_id = project_id
        self._entity_types = entity_types
        self._tenant_id = tenant_id
        self._release_windows = release_windows
        self._recover_missing = recover_missing
        self._scratch_run_id = scratch_run_id
        self._scratch_generation = scratch_generation
        self._progress_callback = progress_callback
        self._stage_timings_sec = stage_timings_sec
        self._window_keys: set[str] = set()
        self._pinned_keys = set(self)
        self._known_missing: set[str] = set()

    def prefetch(
        self,
        row_keys: Iterable[str],
        *,
        recover_archived: bool = True,
        source_rows: list[dict[str, Any]] | None = None,
    ) -> None:
        """Load prior contributions for ``row_keys``.

        ``source_rows`` are the rows behind those keys. A key with no
        contribution on this table is then looked up on the tables of the
        mappings this one replaces, where the same identity values hash to a
        different row key.
        """
        missing = {key for key in row_keys if key not in self and key not in self._known_missing}
        if not missing:
            return
        loaded = lookup_existing_contributions(
            self._session,
            datatable_id=self._datatable_id,
            entity_types=self._entity_types,
            tenant_id=self._tenant_id,
            project_id=self._project_id,
            row_keys=missing,
            stage_timings_sec=self._stage_timings_sec,
        )
        unresolved = missing - set(loaded)
        if self._replaced_tables is not None and source_rows and unresolved:
            loaded.update(self._replaced_priors(self._replaced_tables, unresolved, source_rows))
        if recover_archived and self._recover_missing is not None:
            loaded.update(self._recover_missing(sorted(missing - set(loaded))))
        self.update(loaded)
        self._known_missing.update(missing - set(loaded))
        if self._release_windows:
            self._window_keys.update(missing)

    def _replaced_priors(
        self,
        replaced: ReplacedTableLookup,
        row_keys: set[str],
        source_rows: list[dict[str, Any]],
    ) -> dict[str, ExistingContribution]:
        """Priors on replaced tables, re-keyed to this table's row keys.

        The nearest replaced table wins: a later version's contribution names
        the entity the earlier versions handed over.
        """
        identities_by_key = identities_by_row_key(
            source_rows, datatable_id=self._datatable_id, validation=replaced.validation
        )
        found: dict[str, ExistingContribution] = {}
        for datatable_id in replaced.datatable_ids:
            current_key_by_replaced_key = {
                _row_key(datatable_id, identities_by_key[key]): key
                for key in row_keys
                if key in identities_by_key and key not in found
            }
            if not current_key_by_replaced_key:
                break
            for replaced_key, prior in lookup_existing_contributions(
                self._session,
                datatable_id=datatable_id,
                entity_types=self._entity_types,
                tenant_id=self._tenant_id,
                project_id=self._project_id,
                row_keys=current_key_by_replaced_key,
                stage_timings_sec=self._stage_timings_sec,
            ).items():
                key = current_key_by_replaced_key[replaced_key]
                found[key] = replace(cast(ExistingContributionRef, prior), row_key=key)
        return found

    def __setitem__(self, key: str, value: ExistingContribution) -> None:
        super().__setitem__(key, value)
        if getattr(self, "_release_windows", False):
            self._window_keys.add(key)

    def release_window(self) -> None:
        if not self._release_windows:
            return
        for key in self._window_keys - self._pinned_keys:
            self.pop(key, None)
        self._known_missing.difference_update(self._window_keys)
        self._window_keys.clear()

    def iter_prior_keys(self) -> Iterator[str]:
        """Check bounded source-key pages before loading candidate entity metadata.

        The covering source-key index excludes completed/failed current keys
        before scoped entity probes. Keyset pages bound each SQL statement and
        expose progress even when every checked key is already current.
        """
        contribution = EntityTabularContribution
        # The coarse page contains no output metadata; branch eligibility is
        # checked after protected keys are removed, keeping this scan index-only.
        source = contribution.__table__.c  # type: ignore[attr-defined]
        source_keys = sa_select(source.row_key).where(
            source.datatable_id == self._datatable_id,
            source.tenant_id == self._tenant_id,
        )
        entities = sa_select(1).where(
            col(Entity.id) == col(contribution.entity_id),
            col(Entity.entity_type).in_(self._entity_types),
            branch_scope_clause(Entity),
        )
        entities = _tenant_filter(entities, Entity, self._tenant_id)
        if self._project_id is not None:
            entities = entities.where(col(Entity.project_id) == self._project_id)
        checked = 0
        after: str | None = None
        report_progress(self._progress_callback, "stale_entity_key_candidates", 0, None)
        while True:
            page_query = source_keys
            if after is not None:
                page_query = page_query.where(source.row_key > after)
            page = (
                self._session.execute(
                    page_query.distinct().order_by(source.row_key).limit(_PRIOR_KEY_PAGE_SIZE)
                )
                .scalars()
                .all()
            )
            if not page:
                return
            page_keys = values(column("row_key", String), name="checked_prior_keys").data(
                [(key,) for key in page]
            )
            protected_keys = sa_select(page_keys.c.row_key)
            if self._scratch_run_id is not None and self._scratch_generation is not None:
                run_entity = TabularMaterializationRunEntity
                run_key = TabularMaterializationRunKey
                protected_keys = protected_keys.where(
                    ~exists(
                        sa_select(1)
                        .select_from(run_entity)
                        .where(
                            col(run_entity.run_id) == self._scratch_run_id,
                            col(run_entity.generation) == self._scratch_generation,
                            col(run_entity.row_key) == page_keys.c.row_key,
                        )
                    ),
                    ~exists(
                        sa_select(1)
                        .select_from(run_key)
                        .where(
                            col(run_key.run_id) == self._scratch_run_id,
                            col(run_key.generation) == self._scratch_generation,
                            col(run_key.kind) == _ENTITY_KEY_KIND,
                            col(run_key.key) == page_keys.c.row_key,
                        )
                    ),
                )
            unseen = protected_keys.cte("unseen_prior_keys").prefix_with("MATERIALIZED")
            refs = sa_select(1).where(
                col(contribution.row_key) == unseen.c.row_key,
                col(contribution.datatable_id) == self._datatable_id,
                branch_scope_clause(contribution),
                exists(entities),
            )
            refs = _tenant_filter(refs, contribution, self._tenant_id)
            if self._project_id is not None:
                refs = refs.where(col(contribution.project_id) == self._project_id)
            # Prevent decorrelation from scanning all entity metadata before the
            # bounded, protected-key subtraction has eliminated current rows.
            statement = (
                sa_select(unseen.c.row_key)
                .where(exists(refs.limit(1).offset(0)))
                .order_by(unseen.c.row_key)
            )
            result = self._session.execute(statement)
            try:
                yield from measured_sql_rows(result.scalars().partitions(_PRIOR_KEY_PAGE_SIZE))
            finally:
                result.close()
            checked += len(page)
            report_progress(self._progress_callback, "stale_entity_key_candidates", checked, None)
            after = page[-1]

    def prior_count(self) -> int:
        return sum(1 for _key in self.iter_prior_keys())

    def all_entities_owned_by_branch(self, project_branch_id: uuid.UUID | None) -> bool:
        if project_branch_id is None:
            return True
        stmt = (
            select(Entity.id)
            .join(
                EntityTabularContribution,
                col(EntityTabularContribution.entity_id) == col(Entity.id),
            )
            .where(
                col(EntityTabularContribution.datatable_id).in_(
                    [
                        self._datatable_id,
                        *(self._replaced_tables.datatable_ids if self._replaced_tables else ()),
                    ]
                ),
                col(Entity.entity_type).in_(self._entity_types),
                col(Entity.project_branch_id).is_distinct_from(project_branch_id),
            )
            .limit(1)
        )
        stmt = _tenant_filter(stmt, EntityTabularContribution, self._tenant_id)
        return self._session.execute(stmt).first() is None


__all__ = [
    "ExistingContribution",
    "ExistingContributionCache",
    "ExistingContributionRef",
    "ReplacedTableLookup",
    "contribution_id_for_scope",
    "lookup_existing_contributions",
    "prior_in_scope",
]
