"""The reader-side governor applied beneath every data table read path."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import bindparam, text
from sqlmodel import Session

from backend.core.tables.access.files import file_access
from backend.core.tables.access.resolve import current_scope, system_scope
from backend.core.tables.access.schema_markings import canonical_schema_markings
from backend.core.tables.access.scope import (
    ACCESS_TUPLE_COLUMN,
    FileDisposition,
    TableAccessScope,
)

if TYPE_CHECKING:
    import pyarrow as pa


class CompleteCopyRefused(PermissionError):
    """The reader cannot see every row and column, so it cannot copy the table."""


@dataclass(frozen=True)
class ReadGovernor:
    """One reader's row and column rules for one data table."""

    scope: TableAccessScope
    hidden_columns: frozenset[str]
    # A complete copy keeps each row's tuple so the copy is classified the same.
    retain_tuple: bool = False
    require_all_rows: bool = False
    # Only the selected-row boundary may inspect before its own MAC/filter checks.
    physical_verification: Literal["visible", "groups"] | None = None

    @classmethod
    def for_table(
        cls, session: Session, datatable: Any, scope: TableAccessScope | None = None
    ) -> ReadGovernor:
        return cls.for_tables(session, [datatable], scope)[datatable.id]

    @classmethod
    def for_tables(
        cls, session: Session, datatables: Sequence[Any], scope: TableAccessScope | None = None
    ) -> dict[Any, ReadGovernor]:
        """Resolve a catalog page or SQL input set without per-table queries."""
        if not datatables:
            return {}
        scopes = {
            project: scope or current_scope(session, project)
            for project in {table.project_id for table in datatables}
        }
        if all(item.unrestricted for item in scopes.values()):
            return {table.id: cls(scopes[table.project_id], frozenset()) for table in datatables}
        identifiers = [table.id for table in datatables]
        visible = {
            identifier: project
            for identifier, project in session.execute(
                text(
                    "SELECT id,project_id FROM data_tables t WHERE id IN :tables "
                    "AND (NOT coalesce("
                    "(to_jsonb(t)->>'row_authentication_required')::boolean,false) "
                    "OR EXISTS(SELECT 1 FROM jsonb_array_elements(t.columns::jsonb) c "
                    "WHERE c->>'name'='__lodge_access_sources'))"
                ).bindparams(bindparam("tables", expanding=True)),
                {"tables": identifiers},
            ).all()
        }
        restrictions = session.execute(
            text(
                "SELECT r.datatable_id,coalesce(c.value->>'name',r.column_name),r.access_tuple_id "
                "FROM access_column_requirements r JOIN data_tables t "
                "ON t.id=r.datatable_id AND t.project_id=r.project_id "
                "LEFT JOIN LATERAL jsonb_array_elements(t.columns::jsonb) c(value) "
                "ON lower(c.value->>'name')=r.column_name WHERE r.datatable_id IN :tables"
            ).bindparams(bindparam("tables", expanding=True)),
            {"tables": identifiers},
        ).all()
        tables_by_id = {table.id: table for table in datatables}
        hidden_by_id = {}
        for table in datatables:
            if visible.get(table.id) != table.project_id:
                raise PermissionError("table is not available to this principal")
        markings = canonical_schema_markings(
            session, [(table, getattr(table, "columns", None) or []) for table in datatables]
        )
        for table, requirements in zip(datatables, markings, strict=True):
            reader = scopes[table.project_id]
            hidden_by_id[table.id] = {
                name.casefold()
                for name, required in requirements.items()
                if required is None or not required <= reader.cleared_markings
            }
        for identifier, name, tuple_id in restrictions:
            reader = scopes[tables_by_id[identifier].project_id]
            if not reader.sees_tuple(tuple_id):
                hidden_by_id[identifier].add(name.casefold())
        return {
            table.id: cls(scopes[table.project_id], frozenset(hidden_by_id[table.id]))
            for table in datatables
        }

    @classmethod
    def for_schemas(
        cls,
        session: Session,
        datatable: Any,
        schemas: Sequence[Sequence[Mapping[str, Any]]],
        *,
        governor: ReadGovernor | None = None,
    ) -> list[ReadGovernor]:
        """Retain saved schema restrictions alongside the table's current rules."""
        if not schemas:
            return []
        current = governor or cls.for_table(session, datatable)
        if current.unrestricted or current.physical_verification is not None:
            return [current] * len(schemas)
        markings = canonical_schema_markings(session, [(datatable, schema) for schema in schemas])
        return [
            replace(
                current,
                hidden_columns=current.hidden_columns
                | frozenset(
                    name.casefold()
                    for name, required in requirements.items()
                    if required is None or not required <= current.scope.cleared_markings
                ),
            )
            for requirements in markings
        ]

    @classmethod
    def for_snapshot(
        cls,
        session: Session,
        datatable: Any,
        transaction_id: uuid.UUID | None,
        *,
        governor: ReadGovernor | None = None,
    ) -> ReadGovernor:
        """Keep saved schema labels when a canonical caller selects history."""
        current = governor or cls.for_table(session, datatable)
        if transaction_id is None:
            return current
        from backend.core.tables.duckdb.storage import _resolve_transaction

        transaction = _resolve_transaction(session, datatable, transaction_id)
        return cls.for_schemas(session, datatable, [transaction.schema_snapshot], governor=current)[
            0
        ]

    @classmethod
    def for_complete_copy(
        cls, session: Session, datatable: Any, *, inspect_rows: bool = False
    ) -> ReadGovernor:
        """A governor for copying a whole table (archive, restore source).

        A copy made by a reader who cannot see every row would silently lose the
        rest. Physical readers can inspect every row and refuse any hidden
        value. Metadata-only callers conservatively require complete project
        tuple visibility because they do not read the actual population.
        """
        scope = current_scope(session, datatable.project_id)
        if scope.unrestricted:
            return cls(scope, frozenset())
        hidden = cls.for_table(session, datatable, scope).hidden_columns
        if hidden or (
            not inspect_rows
            and not session.scalar(
                text("SELECT lodge_project_copy_complete(:project)"),
                {"project": datatable.project_id},
            )
        ):
            raise CompleteCopyRefused("copying a table needs access to all of its rows and columns")
        return cls(scope, frozenset(), retain_tuple=True, require_all_rows=inspect_rows)

    @classmethod
    def system(cls) -> ReadGovernor:
        """Reviewed system worker jobs only; any other caller is refused."""
        return cls(system_scope(), frozenset())

    @property
    def unrestricted(self) -> bool:
        return self.scope.unrestricted

    def disposition(self, data_file: Any) -> FileDisposition:
        if self.require_all_rows or self.physical_verification == "groups":
            # A stored summary cannot prove the actual population. Read and
            # inspect it instead of pruning an unseen row or a whole file.
            return FileDisposition.MIXED
        summary = file_access(data_file)
        if summary is None:
            return self.scope.disposition(None, True)
        return self.scope.disposition(summary.tuples, summary.has_open_rows)

    def skips(self, data_file: Any) -> bool:
        """Nothing in the file is visible, so it need not be fetched at all."""
        return self.disposition(data_file) is FileDisposition.NONE_VISIBLE

    def counts_are_exact(self, data_file: Any) -> bool:
        """The file's live row count is the count of rows this reader may see."""
        return self.disposition(data_file) is FileDisposition.ALL_VISIBLE

    def projection(self, columns: Sequence[str] | None) -> list[str] | None:
        """A requested projection, widened so the tuple column is always read."""
        if columns is None or self.unrestricted:
            return None if columns is None else list(columns)
        return (
            [*columns, ACCESS_TUPLE_COLUMN] if ACCESS_TUPLE_COLUMN not in columns else list(columns)
        )

    def apply(self, table: "pa.Table", *, keep_tuple_column: bool = False) -> "pa.Table":
        """Rows this reader may see, without hidden columns."""
        if self.require_all_rows and table.num_rows and ACCESS_TUPLE_COLUMN in table.column_names:
            import pyarrow.compute as _compute

            pc: Any = _compute
            if not pc.all(self.scope.row_mask(table.column(ACCESS_TUPLE_COLUMN))).as_py():
                raise CompleteCopyRefused("copying a table needs access to all of its rows")
        table = self.scope.govern_rows(
            table, keep_tuple_column=keep_tuple_column or self.retain_tuple
        )
        return self.scope.govern_columns(table, self.hidden_columns)

    def apply_frame(self, frame: Any) -> Any:
        """The pandas form of :meth:`apply`."""
        if not self.unrestricted and ACCESS_TUPLE_COLUMN in frame.columns:
            tuples = frame[ACCESS_TUPLE_COLUMN]
            admitted = tuples.isna() | tuples.isin(self.scope.visible_tuples)
            if self.require_all_rows and not admitted.all():
                raise CompleteCopyRefused("copying a table needs access to all of its rows")
            frame = frame[admitted]
            if not self.retain_tuple:
                frame = frame.drop(columns=[ACCESS_TUPLE_COLUMN])
        hidden = [name for name in frame.columns if name not in self.visible_columns([name])]
        return frame.drop(columns=hidden) if hidden else frame

    def apply_rows(self, rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """The dict form of :meth:`apply`, for bounded row lists."""
        kept: list[dict[str, Any]] = []
        for row in rows:
            if not self.scope.sees_tuple(row.get(ACCESS_TUPLE_COLUMN)):
                if self.require_all_rows:
                    raise CompleteCopyRefused("copying a table needs access to all of its rows")
                continue
            kept.append(
                {name: value for name, value in row.items() if name in self.visible_columns([name])}
            )
        return kept

    def visible_columns(self, names: Sequence[str]) -> list[str]:
        """The names a reader may select; viewers never select the tuple column."""
        from backend.core.tables.access.row_provenance import ROW_PROVENANCE_COLUMN

        return [
            name
            for name in names
            if name.casefold() not in self.hidden_columns
            and (
                self.unrestricted
                or self.retain_tuple
                or name not in {ACCESS_TUPLE_COLUMN, ROW_PROVENANCE_COLUMN}
            )
        ]

    def empty_table(self, datatable: Any) -> "pa.Table":
        """A zero-row table with the declared columns this reader may see."""
        from backend.core.tables.duckdb.arrow_schema import _schema_from_datatable

        schema = _schema_from_datatable(datatable)
        return schema.empty_table().select(self.visible_columns(schema.names))
