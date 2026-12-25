"""Shared helpers for spreadsheet workspace API tests."""

# ruff: noqa: F401

from __future__ import annotations

import io
import uuid

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlmodel import Session, select

from backend.core.spreadsheets.workbook import (
    DEFAULT_WORKSHEET_COLUMN_COUNT,
    DEFAULT_WORKSHEET_ROW_COUNT,
)
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.documents.collab_documents import CollabDocument
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.assets import AssetKind
from backend.modules.object_storage.local import LocalFilesystemBackend

pytestmark = pytest.mark.integration
_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _workbook_bytes() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws["A1"] = "Name"
    ws["B1"] = "Amount"
    ws["A2"] = "Alpha"
    ws["B2"] = 42
    second = wb.create_sheet("Notes")
    second["A1"] = "Source workbook"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


__all__ = [name for name in globals() if not name.startswith("__")]
