"""Every public app read enforces the ``embed`` operation on what it returns.

A read registered through ``backend/api/public_apps`` (the ``PublicRead``
catalogues) runs inside ``public_disclosure()``. Row-level security already
limits it to what the viewer may read; releasing a record to a published app
also requires ``embed``, which only the canonical admission helpers add. So
each endpoint's defining module (or its guard's module), or a backend module
it imports within a bounded depth, must reference ``public_embed``,
``record_admission`` or ``operation_gate`` (whose predicates add ``embed``
under public disclosure), or call ``denied_operations``.

Reads that return no records (basemap styles, tiles, glyphs and sprites, 3D
tile proxies, overlay tiles, type definitions, artifact job status) are exempt
by name, each with its reason.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
from functools import cache
from pathlib import Path

import pytest

from backend.api.public_apps.documents import PUBLIC_DOCUMENT_READS
from backend.api.public_apps.network import PUBLIC_NETWORK_READS
from backend.api.public_apps.ontology import PUBLIC_ONTOLOGY_READS
from backend.api.public_apps.reads import PublicRead

PUBLIC_READS: tuple[PublicRead, ...] = (
    PUBLIC_NETWORK_READS + PUBLIC_ONTOLOGY_READS + PUBLIC_DOCUMENT_READS
)

ADMISSION_MODULES = frozenset(
    {
        "backend.modules.permissions.data_access.operation_gate",
        "backend.modules.permissions.data_access.public_embed",
        "backend.modules.permissions.data_access.record_admission",
    }
)
ADMISSION_CALL = "denied_operations"

#: How many import hops from the defining module are followed.
MAX_DEPTH = 2

#: Shared infrastructure every handler imports. Following it would let any
#: module satisfy the contract through an unrelated helper (``deps`` refuses
#: asset writes with ``denied_operations``), so it is never traversed.
NOT_TRAVERSED = (
    "backend.api.deps",
    "backend.api.auth",
    "backend.config",
    "backend.core.auth",
    "backend.core.authz",
    "backend.core.db",
    "backend.core.middleware",
    "backend.models",
    "backend.modules.permissions",
)

#: Reads that return no ontology records, by operation id.
EXEMPT: dict[str, str] = {
    "public_app_basemap_styles": "lists configured basemap style names",
    "public_app_basemap_config": "basemap style configuration, no project records",
    "public_app_basemap_tile": "raster basemap tile proxy",
    "public_app_basemap_vector_tile": "vector basemap tile proxy",
    "public_app_basemap_style_document": "basemap style document proxy",
    "public_app_basemap_tilejson": "basemap TileJSON proxy",
    "public_app_basemap_style_tile": "basemap style tile proxy",
    "public_app_basemap_glyphs": "font glyph ranges",
    "public_app_basemap_sprite": "basemap sprite sheet",
    "public_app_geo_overlay_tile": "raster overlay tile proxy",
    "public_app_tiles3d_config": "3D tile set configuration",
    "public_app_tiles3d_tileset": "3D tile set proxy",
    "public_app_tiles3d_content": "3D tile content proxy",
    "public_app_network_graph_artifact_request": (
        "owner-bound job status; changed viewer authority redacts saved counts and errors"
    ),
    "public_app_network_cancel_analysis": (
        "owner-bound cancellation; changed viewer authority redacts saved counts and errors"
    ),
    "public_app_effective_ontology": "type and relationship definitions, no records",
    "public_app_entity_types": "entity type definitions, no records",
}

_REPO_ROOT = Path(__file__).resolve().parents[4]


def _source_path(module: str) -> Path | None:
    """The source file of a ``backend`` module, found without importing it."""

    base = _REPO_ROOT.joinpath(*module.split("."))
    for path in (base.with_suffix(".py"), base / "__init__.py"):
        if path.is_file():
            return path
    return None


def _traversed(module: str) -> bool:
    """Whether an imported module may carry the root's enforcement.

    Shared infrastructure is skipped, and so is any other route module: a
    handler does not enforce anything by importing a sibling router.
    """
    if any(module == root or module.startswith(root + ".") for root in NOT_TRAVERSED):
        return False
    path = _source_path(module)
    return path is not None and "APIRouter(" not in path.read_text()


@cache
def _scan(module: str) -> tuple[bool, tuple[str, ...]]:
    """Whether ``module`` references admission directly, and the backend modules it imports."""

    path = _source_path(module)
    if path is None:
        return False, ()
    tree = ast.parse(path.read_text())
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imported.append(node.module)
            imported.extend(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
    references = any(name in ADMISSION_MODULES for name in imported) or any(
        isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Name) and node.func.id == ADMISSION_CALL)
            or (isinstance(node.func, ast.Attribute) and node.func.attr == ADMISSION_CALL)
        )
        for node in ast.walk(tree)
    )
    backend_modules = tuple(
        dict.fromkeys(
            name
            for name in imported
            if name.startswith("backend.") and _source_path(name) is not None
        )
    )
    return references, backend_modules


def _enforces(roots: Iterable[str]) -> bool:
    frontier = list(dict.fromkeys(roots))
    seen = set(frontier)
    for depth in range(MAX_DEPTH + 1):
        following: list[str] = []
        for module in frontier:
            references, imported = _scan(module)
            if references:
                return True
            if depth == MAX_DEPTH:
                continue
            for name in imported:
                if name not in seen and _traversed(name):
                    seen.add(name)
                    following.append(name)
        frontier = following
    return False


def _roots(read: PublicRead) -> list[str]:
    roots = [read.endpoint.__module__]
    if read.guard is not None:
        roots.append(read.guard.__module__)
    return roots


@pytest.mark.parametrize(
    "read",
    [read for read in PUBLIC_READS if read.operation_id not in EXEMPT],
    ids=lambda read: read.operation_id,
)
def test_public_read_enforces_embed(read: PublicRead) -> None:
    assert _enforces(_roots(read)), (
        f"{read.operation_id} ({read.endpoint.__module__}.{read.endpoint.__qualname__}) "
        "serves records to a published app but neither it nor a module it imports "
        "applies public_embed, record_admission or denied_operations"
    )


def test_exemptions_name_live_record_free_reads() -> None:
    operation_ids = {read.operation_id for read in PUBLIC_READS}
    assert not set(EXEMPT) - operation_ids, "stale exemptions"
    assert len(operation_ids) == len(PUBLIC_READS), "operation ids must be unique"


def test_the_scan_sees_through_one_import_hop() -> None:
    """The traversal itself: a handler that delegates to an admitting module passes."""

    assert _enforces(["backend.api.network.site_model_transform_reviews"])
    assert not _enforces(["backend.api.network.basemap"])
