"""Asset adapters that enumerate provenance coverage units."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, col, select

from backend.api.asset_provenance_coverage.models import Coverage
from backend.models.assets.provenance_operations import AssetUnitProvenance
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.models.transforms import Transform
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.network_entities import NetworkWorkspaceEntity
from backend.modules.assets import AssetKind


def coverage_for_asset(session: Session, asset: Any) -> Coverage:
    if isinstance(asset, DocumentWorkspace):
        return _document_workspace_coverage(asset.materialized_text or "")
    if isinstance(asset, SpreadsheetWorkspace):
        return _spreadsheet_workspace_coverage(_dict(asset.state_json))
    if isinstance(asset, NetworkWorkspace):
        return _network_workspace_coverage(session, asset)
    if isinstance(asset, Transform):
        return _transform_coverage(asset)
    return Coverage(unit="lineage_edge", all_units=frozenset())


def current_unit_origin_classes(
    session: Session,
    asset: Any,
    coverage: Coverage,
) -> dict[str, str]:
    if not coverage.enabled:
        return {}
    query_unit_keys = set(coverage.all_units)
    query_unit_keys.add("asset:whole")
    rows = session.exec(
        select(AssetUnitProvenance.unit_key, AssetUnitProvenance.origin_class).where(
            col(AssetUnitProvenance.tenant_id) == getattr(asset, "tenant_id", None),
            col(AssetUnitProvenance.asset_kind) == _kind_for_model(asset),
            col(AssetUnitProvenance.asset_id) == asset.id,
            col(AssetUnitProvenance.unit_key).in_(list(query_unit_keys)),
        )
    ).all()
    for unit_key, origin_class in rows:
        if unit_key == "asset:whole":
            return {coverage_unit: origin_class for coverage_unit in coverage.all_units}
    return {unit_key: origin_class for unit_key, origin_class in rows}


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _kind_for_model(asset: Any) -> str:
    if isinstance(asset, DocumentWorkspace):
        return AssetKind.DOCUMENT_WORKSPACE.value
    if isinstance(asset, SpreadsheetWorkspace):
        return AssetKind.SPREADSHEET_WORKSPACE.value
    if isinstance(asset, NetworkWorkspace):
        return AssetKind.NETWORK_WORKSPACE.value
    if isinstance(asset, Transform):
        return AssetKind.TRANSFORM.value
    raise TypeError(f"Unsupported coverage asset model: {type(asset).__name__}")


def _document_workspace_coverage(text: str) -> Coverage:
    units: set[str] = set()
    offset = 0
    for index, raw in enumerate(text.split("\n\n")):
        content = raw.strip()
        start = text.find(raw, offset)
        if start < 0:
            start = offset
        end = start + len(raw)
        offset = end + 2
        if content:
            units.add(f"paragraph:{index}:{start}:{end}")
    return Coverage(unit="paragraph", all_units=frozenset(units))


def _spreadsheet_workspace_coverage(state_json: dict[str, Any]) -> Coverage:
    units: set[str] = set()
    for sheet_id, sheet in _sheets(state_json).items():
        sheet_name = _sheet_name(sheet_id, sheet)
        cell_data = sheet.get("cellData") if isinstance(sheet, dict) else {}
        if not isinstance(cell_data, dict):
            continue
        for row_key, row_data in cell_data.items():
            if not isinstance(row_data, dict):
                continue
            try:
                row = int(str(row_key))
            except ValueError:
                continue
            for col_key in row_data:
                try:
                    col = int(str(col_key))
                except ValueError:
                    continue
                units.add(_cell_unit(sheet_name, row, col))
    return Coverage(unit="cell", all_units=frozenset(units))


def _network_workspace_coverage(session: Session, asset: NetworkWorkspace) -> Coverage:
    entity_ids = session.exec(
        select(NetworkWorkspaceEntity.entity_id).where(
            col(NetworkWorkspaceEntity.workspace_id) == asset.id
        )
    ).all()
    units = {f"entity:{entity_id}" for entity_id in entity_ids}
    return Coverage(unit="network", all_units=frozenset(units or {"asset:whole"}))


def _transform_coverage(asset: Transform) -> Coverage:
    units = {"step:definition"}
    for raw_input in asset.inputs or []:
        if isinstance(raw_input, dict):
            name = raw_input.get("name") or raw_input.get("input_name")
            if isinstance(name, str) and name:
                units.add(f"input:{name}")
    if asset.output_asset_kind and asset.output_asset_id:
        units.add("output:asset")
    return Coverage(unit="transform", all_units=frozenset(units))


def _sheets(state_json: dict[str, Any]) -> dict[str, Any]:
    sheets = state_json.get("sheets")
    return sheets if isinstance(sheets, dict) else {}


def _sheet_name(sheet_id: str, sheet: Any) -> str:
    if isinstance(sheet, dict) and isinstance(sheet.get("name"), str):
        return sheet["name"]
    return str(sheet_id)


def _cell_unit(sheet: str, row: int, col: int) -> str:
    return f"{sheet}:{_cell_ref(row, col)}"


def _cell_ref(row: int, col: int) -> str:
    col += 1
    letters = ""
    while col:
        col, rem = divmod(col - 1, 26)
        letters = chr(65 + rem) + letters
    return f"{letters}{row + 1}"


__all__ = ["coverage_for_asset", "current_unit_origin_classes"]
