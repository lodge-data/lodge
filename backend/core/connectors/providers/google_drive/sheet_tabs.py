"""Tab ids of a native Google Sheet, read through the Sheets API.

A tab's id is the ``gid`` in its URL, so a link can open the exact tab.
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.core.connectors.providers.google_drive.auth import build_sheets_service


@dataclass(frozen=True)
class SheetTab:
    """One tab of a native Google Sheet: its live title and numeric ``gid``."""

    title: str
    sheet_id: int


def sheet_tabs_sync(credentials: dict, file_id: str) -> list[SheetTab]:
    """Each tab of a native Google Sheet in workbook order."""
    response = (
        build_sheets_service(credentials)
        .spreadsheets()
        .get(spreadsheetId=file_id, fields="sheets.properties(sheetId,title)")
        .execute()
    )
    tabs: list[SheetTab] = []
    for sheet in response.get("sheets") or []:
        props = sheet.get("properties") or {}
        if "sheetId" not in props:
            continue
        tabs.append(
            SheetTab(
                title=str(props.get("title") or "").strip(),
                sheet_id=int(props["sheetId"]),
            )
        )
    return tabs


def sheet_tab_ids_sync(credentials: dict, file_id: str) -> dict[str, int]:
    """Each tab's id by its title, with surrounding spaces stripped."""
    return {tab.title: tab.sheet_id for tab in sheet_tabs_sync(credentials, file_id)}
