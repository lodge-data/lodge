"""A model's editor restriction covers every change to the model itself."""

from __future__ import annotations

from sqlmodel import Session

from backend.core.auth.asset_capability import require_assets_write
from backend.models.modeling.lifecycle import ModelAsset
from backend.modules.assets import AssetKind

# Changing settings, training a new version and releasing or deploying one all
# change what the model is. Inference only uses it.
MODEL_CHANGE_CAPABILITIES = frozenset({"model.write", "model.train", "model.release"})


def require_model_change_allowed(session: Session, model: ModelAsset, capability: str) -> None:
    """Refuse ``capability`` on ``model`` for someone its editor restriction excludes."""
    if capability in MODEL_CHANGE_CAPABILITIES:
        require_assets_write(
            session,
            project_id=model.project_id,
            asset_kind=AssetKind.MODEL,
            asset_ids=[model.id],
        )
