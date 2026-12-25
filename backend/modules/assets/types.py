"""Types for the asset kind registry.

:class:`AssetKind` is the canonical string enum of every addressable
asset the product exposes. Some kinds are hidden from the gallery and
exist only for lineage or realtime routing. :class:`AssetModule` is the
per-kind metadata bundle the registry returns: model class (resolved
lazily to avoid import cycles), table name, display strings, icon
identifier, project-scope flag, URL template, and the discriminators
that downstream systems use to decide where the asset surfaces (gallery
visibility, "New" menu eligibility, whether the asset is also a
workspace).

``AssetModule`` uses ``kw_only=True`` so the follow-up
``WorkspaceModule`` subclass can add additional non-default fields.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Optional

from backend.models.assets.kinds import AssetKind as AssetKind

if TYPE_CHECKING:
    from sqlmodel import SQLModel


@dataclass(frozen=True, kw_only=True)
class AssetModule:
    """Metadata bundle for a single :class:`AssetKind`.

    ``model_loader`` is a zero-argument callable that returns the
    SQLModel class for this kind. Using a loader instead of a direct
    reference keeps this module import-cycle-free: the registry can be
    imported anywhere without pulling in all model modules eagerly.

    ``creatable`` controls whether the kind appears in the gallery's
    "New" menu. ``gallery_visible`` controls whether it appears in the
    artifact gallery at all. ``is_workspace`` discriminates kinds that
    also have a :class:`WorkspaceModule` (added with the workspace
    registry); the macro test cross-validates the two registries when
    that lands.
    """

    kind: AssetKind
    table_name: str
    display_name: str
    display_plural: str
    icon: str
    is_project_scoped: bool
    route_template: str
    model_loader: Callable[[], type["SQLModel"]]

    # Column names the workspace union service uses to normalize a row
    # into an :class:`AssetDescriptor`. ``name_column`` is required;
    # the others default to "not available on this kind".
    name_column: str = "name"
    size_column: Optional[str] = None
    owner_column: Optional[str] = None
    source_column: Optional[str] = None

    creatable: bool = False
    gallery_visible: bool = True
    is_workspace: bool = False
