"""Find the table a plan's ``from`` names, making it from a file when needed."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlmodel import Session, col, select

from backend.core.agent.asset_access import (
    admitted_agent_assets,
    agent_asset_read_scope,
    require_agent_asset,
)
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.project_capabilities import require_project_capabilities
from backend.core.agent.provenance import emitter_from_invocation
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import branch_scope_clause, visible_scoped_row_or_none
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.files.table_promotion import (
    PromotedTable,
    TablePromotionError,
    promote_file_to_tables,
)
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.tenant_scoped import project_storage_scope

_NAMED_LIMIT = 30
#: How a table made from one sheet of a workbook is named after its file.
_SHEET_SEPARATOR = " - "


class TableFinder:
    """Resolves each ``from`` once, so a table several types share is one row."""

    def __init__(
        self,
        session_factory: Any,
        *,
        project: Project,
        user_id: uuid.UUID | None,
        auth_user: AuthUser | None,
        context: AgentInvocationContext | None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project.id
        self._tenant_id = project.tenant_id
        self._user_id = user_id
        self._auth_user = auth_user
        self._context = context
        self._found: dict[str, uuid.UUID] = {}

    def resolve(self, session: Session, source: str) -> DataTable:
        """The table ``source`` names, or a ValueError that lists what there is."""
        table_id = self._found.get(source)
        if table_id is None:
            table_id = self._table_id(session, source)
            self._found[source] = table_id
        table = session.get(DataTable, table_id)
        if table is None:
            raise ValueError(f"table {source!r} is no longer there")
        if not table.row_count:
            raise ValueError(
                f"{table.display_name!r} has column headings but no rows. Ask the person for the "
                "file with its rows"
            )
        return table

    def _table_id(self, session: Session, source: str) -> uuid.UUID:
        # Files first: a table made from an earlier upload keeps the file's name,
        # and a newer upload of that name must not load the old rows. The same
        # bytes give back the table they already made.
        files = self._files(session, source)
        if files:
            return self._from_file(session, files[0], source)
        # "book.xlsx - Sheet". Either name may hold the separator itself, so the
        # longest file name that exists wins.
        book, separator, sheet = source.rpartition(_SHEET_SEPARATOR)
        while separator:
            files = self._files(session, book)
            if files:
                return self._from_file(session, files[0], book, sheet=sheet)
            book, separator, start = book.rpartition(_SHEET_SEPARATOR)
            sheet = f"{start}{_SHEET_SEPARATOR}{sheet}"
        tables = self._readable(session, AssetKind.DATATABLE, self._tables(session, source))
        if not tables:
            raise ValueError(f"no file or table is named {source!r}. {self._available(session)}")
        if len(tables) > 1:
            listed = "; ".join(f"{t.id} ({t.row_count} rows)" for t in tables[:_NAMED_LIMIT])
            raise ValueError(f"{len(tables)} tables are named {source!r}. Use one id: {listed}")
        self._admit(session, AssetKind.DATATABLE, tables[0].id, source)
        return tables[0].id

    def _readable(self, session: Session, kind: AssetKind, rows: Sequence[Any]) -> list[Any]:
        """Rows this person and their agent may see, so no refusal names another."""
        if not rows:
            return []
        return admitted_agent_assets(
            session,
            project_id=self._project_id,
            asset_kind=kind,
            rows=rows,
            user=self._auth_user,
            record_reads=False,
        )

    def _tables(self, session: Session, source: str) -> list[DataTable]:
        identifier = _uuid_or_none(source)
        if identifier is not None:
            row = visible_scoped_row_or_none(session, DataTable, identifier)
            return [row] if row is not None and self._live(row) else []
        return list(
            session.exec(
                self._scoped(DataTable)
                .where(col(DataTable.archived_at).is_(None))
                .where(col(DataTable.display_name) == source)
                .order_by(col(DataTable.created_at).desc())
            ).all()
        )

    def _files(self, session: Session, source: str) -> list[FileAsset]:
        """Matching files, newest first: a later upload of a name replaces it."""
        identifier = _uuid_or_none(source)
        if identifier is not None:
            row = visible_scoped_row_or_none(session, FileAsset, identifier)
            if row is None or row.project_id != self._project_id or row.deleted_at is not None:
                return []
            return self._readable(session, AssetKind.FILE, [row])
        name = source.removeprefix("inputs/")
        return self._readable(
            session,
            AssetKind.FILE,
            session.exec(
                self._scoped(FileAsset)
                .where(col(FileAsset.deleted_at).is_(None))
                .where((col(FileAsset.filename) == name) | (col(FileAsset.name) == name))
                .order_by(col(FileAsset.created_at).desc())
            ).all(),
        )

    def _scoped(self, model: Any) -> Any:
        return (
            select(model)
            .where(col(model.project_id) == self._project_id)
            .where(col(model.tenant_id) == self._tenant_id)
            .where(branch_scope_clause(model))
        )

    def _live(self, table: DataTable) -> bool:
        return table.project_id == self._project_id and table.archived_at is None

    def _admit(self, session: Session, kind: AssetKind, asset_id: uuid.UUID, source: str) -> None:
        require_agent_asset(
            session,
            project_id=self._project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=self._auth_user,
            detail=f"no file or table is named {source!r}",
        )

    def _from_file(
        self, session: Session, file: FileAsset, source: str, *, sheet: str | None = None
    ) -> uuid.UUID:
        self._admit(session, AssetKind.FILE, file.id, source)
        require_project_capabilities(
            session,
            self._project_id,
            self._auth_user,
            "asset.write.content",
            action="turn a file into a table",
        )
        if not file.blob_key:
            raise ValueError(f"{source!r} has no stored contents yet")
        with (
            agent_asset_read_scope(session, self._project_id, self._auth_user, "File not found"),
            project_storage_scope(self._tenant_id, self._project_id),
        ):
            data = get_object_storage().get(file.blob_key)
        try:
            tables = promote_file_to_tables(
                session_factory=self._session_factory,
                project_id=self._project_id,
                file_id=file.id,
                actor_id=self._user_id,
                tenant_id=self._tenant_id,
                filename=file.filename,
                data=data,
                emitter=emitter_from_invocation(self._context, fallback_user_id=self._user_id),
            )
        except TablePromotionError as exc:
            raise ValueError(f"{source!r} could not be read as a table. {exc}") from exc
        if sheet is not None:
            wanted = sheet.strip().casefold()
            named = [t for t in tables if (t.sheet_name or "").strip().casefold() == wanted]
            if not named:
                raise ValueError(
                    f"{source!r} has no sheet named {sheet!r}. It has: "
                    f"{_sheet_names(file.filename, tables)}"
                )
            tables = named
        if len(tables) > 1:
            raise ValueError(
                f"{source!r} holds several tables. Name one: {_sheet_names(file.filename, tables)}"
            )
        return tables[0].id

    def _available(self, session: Session) -> str:
        """The names someone could have meant."""
        tables = session.exec(
            self._scoped(DataTable)
            .where(col(DataTable.archived_at).is_(None))
            .order_by(col(DataTable.created_at).desc())
            .limit(_NAMED_LIMIT)
        ).all()
        files = session.exec(
            self._scoped(FileAsset)
            .where(col(FileAsset.deleted_at).is_(None))
            .order_by(col(FileAsset.created_at).desc())
            .limit(_NAMED_LIMIT)
        ).all()
        parts = [
            f"{label}: {', '.join(dict.fromkeys(names))}"
            for label, names in (
                (
                    "Tables",
                    [t.display_name for t in self._readable(session, AssetKind.DATATABLE, tables)],
                ),
                ("Files", [f.filename for f in self._readable(session, AssetKind.FILE, files)]),
            )
            if names
        ]
        return ". ".join(parts) or "The project has no files or tables yet"


def _sheet_names(filename: str, tables: Sequence[PromotedTable]) -> str:
    """What ``from`` accepts for each table: its sheet, or its own name if two share one."""
    sheets = [table.sheet_name for table in tables]
    return ", ".join(
        repr(f"{filename}{_SHEET_SEPARATOR}{table.sheet_name}")
        if table.sheet_name and sheets.count(table.sheet_name) == 1
        else repr(table.name)
        for table in tables[:_NAMED_LIMIT]
    )


def _uuid_or_none(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


__all__ = ["TableFinder"]
