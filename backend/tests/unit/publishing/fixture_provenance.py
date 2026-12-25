"""Record the provenance required for direct fixture edits to published assets."""

import uuid

from sqlmodel import Session

from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, EmitterEnvelope
from backend.modules.assets import AssetKind
from backend.modules.provenance.mutation_gateway import create_provenance_operation


def record_fixture_edit(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID,
) -> None:
    create_provenance_operation(
        session,
        target_kind=asset_kind,
        target_id=asset_id,
        project_id=project_id,
        tenant_id=tenant_id,
        operation_type="test_fixture_edit",
        emitter=EmitterEnvelope(emitter_kind=EMITTER_KIND_USER_DIRECT, user_id=actor_id),
    )
