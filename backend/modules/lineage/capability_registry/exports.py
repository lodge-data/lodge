"""Publication and export lineage capability declarations."""

from __future__ import annotations

from backend.modules.assets.types import AssetKind
from backend.modules.lineage.capability_contracts import LocatorType
from backend.modules.lineage.capability_registry.common import _export_cap, _publication_cap

_BACKEND_ONLY_ASSET_KINDS = frozenset(
    {
        AssetKind.CONVERSATION,
        AssetKind.NETWORK_GRAPH_PROJECTION,
        AssetKind.TABULAR_ONTOLOGY_MAPPING,
    }
)
_USER_FACING_ASSET_KINDS = tuple(
    kind for kind in AssetKind if kind not in _BACKEND_ONLY_ASSET_KINDS
)

NON_PUBLICATION_EXPORT_SURFACE_IDS: frozenset[str] = frozenset(
    {
        "lineage_bundle_zip",
        "project_bagit_archive",
        "publication_datacite",
        "publication_jsonld",
        "report_docx_pdf",
    }
)

PUBLICATION_EXPORT_CAPABILITIES = (
    _publication_cap(
        "document_workspace",
        label="Document Workspace Publication",
        locator_types=(LocatorType.DOCUMENT_POSITION,),
        related_asset_kinds=(AssetKind.DOCUMENT_WORKSPACE, AssetKind.DOCUMENT),
        tests=("backend/tests/unit/publishing/test_document_workspace_adapter.py",),
    ),
    _publication_cap(
        "network",
        label="Network Publication",
        locator_types=(LocatorType.NETWORK_NODE, LocatorType.NETWORK_EDGE),
        related_asset_kinds=(
            AssetKind.NETWORK_WORKSPACE,
            AssetKind.NETWORK_MAPPING,
            AssetKind.ENTITY,
        ),
        tests=("backend/tests/unit/publishing/test_network_adapter.py",),
    ),
    _publication_cap(
        "spreadsheet",
        label="Spreadsheet Publication",
        locator_types=(LocatorType.SPREADSHEET_RANGE, LocatorType.TABLE_CELL),
        related_asset_kinds=(AssetKind.SPREADSHEET_WORKSPACE, AssetKind.DATATABLE),
        tests=("backend/tests/unit/publishing/test_spreadsheet_adapter.py",),
    ),
    _publication_cap(
        "transform",
        label="Transform Publication",
        locator_types=(LocatorType.TRANSFORM_STEP, LocatorType.TABLE_ROW, LocatorType.TABLE_COLUMN),
        related_asset_kinds=(AssetKind.TRANSFORM, AssetKind.DATATABLE),
        tests=("backend/tests/unit/publishing/test_transform_adapter.py",),
    ),
    _export_cap(
        "lineage_bundle_zip",
        label="Lineage Bundle ZIP Export",
        locator_types=(
            LocatorType.DOCUMENT_POSITION,
            LocatorType.TABLE_CELL,
            LocatorType.ENTITY_PROPERTY,
            LocatorType.PUBLISHED_FRAGMENT,
        ),
        related_asset_kinds=_USER_FACING_ASSET_KINDS,
        tests=(
            "backend/tests/api/access/test_lineage_bundle_export_access.py",
            "backend/tests/api/tabular/test_lineage_bundle_export_datatables.py",
            "backend/tests/api/apps/test_lineage_bundle_export_documents.py",
        ),
    ),
    _export_cap(
        "project_bagit_archive",
        label="Project BagIt Archive",
        locator_types=(LocatorType.PUBLISHED_FRAGMENT, LocatorType.SOURCE_VERSION),
        related_asset_kinds=_USER_FACING_ASSET_KINDS,
        tests=("backend/tests/api/apps/test_bagit.py", "backend/tests/unit/apps/test_bagit.py"),
    ),
    _export_cap(
        "publication_jsonld",
        label="Publication JSON-LD Export",
        locator_types=(LocatorType.PUBLISHED_FRAGMENT,),
        related_asset_kinds=(AssetKind.PUBLISHED_DATASET,),
        tests=("backend/tests/integration/apps/test_publication_jsonld.py",),
    ),
    _export_cap(
        "publication_datacite",
        label="Publication DataCite Export",
        locator_types=(LocatorType.PUBLISHED_FRAGMENT,),
        related_asset_kinds=(AssetKind.PUBLISHED_DATASET,),
        tests=("backend/tests/api/misc/test_datacite.py",),
    ),
    _export_cap(
        "report_docx_pdf",
        label="Report DOCX/PDF Export",
        locator_types=(LocatorType.DOCUMENT_POSITION, LocatorType.PUBLISHED_FRAGMENT),
        related_asset_kinds=(AssetKind.DOCUMENT, AssetKind.PUBLISHED_DATASET),
        tests=("backend/tests/unit/ontology/test_citation_formats.py",),
    ),
)


__all__ = [
    "NON_PUBLICATION_EXPORT_SURFACE_IDS",
    "PUBLICATION_EXPORT_CAPABILITIES",
]
