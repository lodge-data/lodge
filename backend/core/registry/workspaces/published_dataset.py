"""Published dataset (publication) workspace module.

Publications are produced by the publish flow, not user-created from a
"New" menu, so ``creatable=False``. They have no agent capability
(``capability=None``) — chat over a publication is read-only and uses
the snapshot's frozen payload directly. The project resolver enforces
the per-publication visibility policy on top of project access:
personal publications are only visible to their author.
"""

from __future__ import annotations

from fastapi import HTTPException

from backend.core.auth.base import AuthUser
from backend.core.registry.modules import WorkspaceModule, make_project_resolver
from backend.core.registry.state_schemas import PublicationState
from backend.modules.assets.types import AssetKind


def _load_model() -> type:
    from backend.models.publishing import PublishedDataset

    return PublishedDataset


def _enforce_visibility(pub, user: AuthUser) -> None:
    if pub.visibility == "personal" and str(pub.published_by) != user.user_id:
        raise HTTPException(status_code=404, detail="Publication not found")


PUBLISHED_DATASET_MODULE = WorkspaceModule(
    kind=AssetKind.PUBLISHED_DATASET,
    table_name="published_datasets",
    display_name="Publication",
    display_plural="Publications",
    icon="bookmark",
    is_project_scoped=True,
    route_template="/projects/{project_id}/publications/{asset_id}",
    model_loader=_load_model,
    name_column="label",
    owner_column="published_by",
    creatable=False,
    workspace_kind="publication",
    workspace_type="publication",
    capability=None,
    state_schema=PublicationState,
    project_resolver=make_project_resolver(
        _load_model,
        "Publication not found",
        AssetKind.PUBLISHED_DATASET.value,
        "asset.read.metadata",
        post_access=_enforce_visibility,
    ),
    hub_page_key="publication",
    badge_color="rose",
)
