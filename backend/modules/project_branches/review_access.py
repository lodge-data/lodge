"""Which branch changes a reader may see, judged by the project's live record rules.

Every project role can review a branch, but the branch ledger and its commit
trees name the records they change. A change is shown only when the caller may
open the record it changes, decided by the same governed check that opening the
record uses (row-level security plus the operation's own requirements). A
change whose record the caller may not open is never named; reviews count it
as hidden instead. Reports that name records (merge checks, conflicts,
verification) are withheld from a caller who cannot open every changed record.

A caller cleared for the operation on the whole project (every access tuple,
no rule still being applied, no hold) sees everything without a per-row check.
Any other caller is judged per change; a change whose record no longer exists
cannot be judged and is hidden from them.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Generator, Iterable, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from functools import cached_property
from itertools import islice
from typing import Any, Protocol, cast

from sqlalchemy import text
from sqlmodel import Session, col, or_, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.record_admission import hidden_ids
from backend.modules.permissions.data_access.rules import AccessOperation
from backend.modules.permissions.disclosure import is_public_disclosure

#: Rows read, and record ids checked, per batch.
_BATCH = 2_000

_CLEARED_SQL = text("SELECT lodge_project_operation_cleared(:project, :operation)")

Resource = tuple[str, uuid.UUID]


class ChangeRow(Protocol):
    id: uuid.UUID
    resource_kind: str
    resource_id: uuid.UUID


class NamesRecords(Protocol):
    """A branch run's fields that may name records."""

    report: Any
    error: str | None


@dataclass(frozen=True)
class ReviewPage:
    rows: list[Any]
    has_more: bool
    #: Rows on this page the caller may not see; None while a name search is
    #: active, because a count of hidden matches would reveal hidden names.
    hidden: int | None


@dataclass
class ChangeAccess:
    session: Session
    branch: ProjectBranch
    operation: AccessOperation = "read"
    _every_change_readable: bool | None = field(default=None, init=False)

    @cached_property
    def cleared(self) -> bool:
        """True when nothing on this branch can be hidden from the caller."""
        # A public disclosure also needs the embed operation: judge per record.
        return not is_public_disclosure() and bool(
            self.session.execute(
                _CLEARED_SQL,
                {"project": self.branch.project_id, "operation": self.operation},
            ).scalar_one()
        )

    def _operation_type_ids(self, identifiers: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        """Operation type definitions share ``ontology_operation`` with runs but are schema."""
        found: set[uuid.UUID] = set()
        for start in range(0, len(identifiers), _BATCH):
            chunk = identifiers[start : start + _BATCH]
            found.update(
                self.session.exec(
                    select(OntologyOperationTypeDefinition.id)
                    .where(
                        OntologyOperationTypeDefinition.project_id == self.branch.project_id,
                        col(OntologyOperationTypeDefinition.id).in_(chunk),
                        or_(
                            OntologyOperationTypeDefinition.project_branch_id == self.branch.id,
                            main_owned_clause(OntologyOperationTypeDefinition),
                        ),
                    )
                    .execution_options(include_all_project_branches=True)
                ).all()
            )
        return found

    def hidden_resources(self, resources: Iterable[Resource]) -> set[Resource]:
        """The (kind, record id) pairs whose record the caller may not open.

        Ontology schema changes (types, relationship types, operation type
        definitions) carry no record rules and are always shown. A record kind
        with no project-scoped table cannot be judged, so it is hidden from any
        caller who is not cleared.
        """
        if self.cleared:
            return set()
        by_kind: dict[str, list[uuid.UUID]] = defaultdict(list)
        for kind, resource_id in resources:
            by_kind[kind].append(resource_id)
        hidden: set[Resource] = set()
        for kind, identifiers in by_kind.items():
            try:
                asset_kind = AssetKind(kind)
            except ValueError:
                continue
            unique = list(dict.fromkeys(identifiers))
            if kind == "ontology_operation":
                op_type_ids = self._operation_type_ids(unique)
                unique = [resource_id for resource_id in unique if resource_id not in op_type_ids]
                if not unique:
                    continue
            for start in range(0, len(unique), _BATCH):
                chunk = unique[start : start + _BATCH]
                try:
                    # Branch review routes can read the ledger from Main. Check
                    # the changed records in the branch where they are read.
                    with project_branch_scope(self.branch.id):
                        refused = hidden_ids(
                            self.session, self.branch.project_id, asset_kind, chunk, self.operation
                        )
                except ValueError:
                    refused = set(chunk)
                hidden.update((kind, resource_id) for resource_id in refused)
        return hidden

    def hidden(self, rows: Iterable[ChangeRow]) -> set[uuid.UUID]:
        """Ids of the given change rows whose record the caller may not open."""
        listed = list(rows)
        refused = self.hidden_resources((row.resource_kind, row.resource_id) for row in listed)
        return {row.id for row in listed if (row.resource_kind, row.resource_id) in refused}

    def visible(self, rows: Sequence[Any]) -> tuple[list[Any], int]:
        """The rows the caller may see, in order, and how many were hidden."""
        hidden = self.hidden(rows)
        return [row for row in rows if row.id not in hidden], len(hidden)

    def readable(self, query: Any) -> Generator[Any, None, None]:
        """The rows of ``query`` the caller may see, in order, read once in batches.

        Close the iterator (``contextlib.closing``) when stopping early, so the
        server-side cursor ends with it.
        """
        result = self.session.exec(query.execution_options(yield_per=_BATCH))
        try:
            for batch in result.partitions():
                yield from self.visible(batch)[0]
        finally:
            result.close()

    def hidden_in(self, query: Any) -> set[uuid.UUID]:
        """Ids of every row of ``query`` the caller may not see, read once in batches."""
        if self.cleared:
            return set()
        hidden: set[uuid.UUID] = set()
        result = self.session.exec(query.execution_options(yield_per=_BATCH))
        try:
            for batch in result.partitions():
                hidden |= self.hidden(batch)
        finally:
            result.close()
        return hidden

    def page(self, query: Any, *, offset: int, limit: int, searching: bool) -> ReviewPage:
        """One review page of ``query`` (ordered), filtered by the caller's access.

        Without a name search the offset counts ledger rows, so pages stay
        stable and each reports its hidden rows. With a search the offset counts
        only rows the caller may see: neither a page's size nor ``has_more``
        may reveal that a hidden record's name matched.
        """
        if self.cleared or not searching:
            rows = list(self.session.exec(query.offset(offset).limit(limit + 1)).all())
            shown, hidden = self.visible(rows[:limit])
            return ReviewPage(shown, len(rows) > limit, hidden)
        with closing(self.readable(query)) as readable:
            window = list(islice(readable, offset, offset + limit + 1))
        return ReviewPage(window[:limit], len(window) > limit, None)

    def every_change_readable(self) -> bool:
        """Whether the caller may open every record this branch changes."""
        if self._every_change_readable is None:
            self._every_change_readable = self.cleared or not self._any_hidden_change()
        return self._every_change_readable

    def withholds(self, run: NamesRecords) -> bool:
        """Whether a run's record-naming report and error must be withheld.

        A run with nothing in them (a queued or running run) needs no check, so
        polling its status never walks the branch ledger.
        """
        return bool(run.report or run.error) and not self.every_change_readable()

    def _any_hidden_change(self) -> bool:
        query = select(
            ProjectBranchChange.id,
            ProjectBranchChange.resource_kind,
            ProjectBranchChange.resource_id,
        ).where(ProjectBranchChange.branch_id == self.branch.id)
        result = self.session.exec(query.execution_options(yield_per=_BATCH))
        try:
            return any(
                self.hidden(cast(Iterable[ChangeRow], batch)) for batch in result.partitions()
            )
        finally:
            result.close()


__all__ = ["ChangeAccess", "ReviewPage"]
