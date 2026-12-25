"""Queued sources must still have a ready contract at dispatch time."""

from __future__ import annotations

import uuid
from unittest.mock import Mock

from sqlmodel import select

from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.modules.ontology.extraction_batch.runner_config import _BatchRunConfig
from backend.modules.ontology.extraction_batch.runner_worker import _extract_one


def test_disabled_contract_is_rechecked_before_dispatch(world):
    document_id = world.add_document()
    with world.session() as session:
        policy = session.exec(
            select(OntologyProjectionPolicy).where(
                OntologyProjectionPolicy.source_asset_id == document_id
            )
        ).one()
        policy.enabled = False
        session.add(policy)
        session.commit()
    dispatch = Mock(side_effect=AssertionError("disabled source reached paid work"))
    result = _extract_one(
        batch_id=uuid.uuid4(),
        document_id=document_id,
        project_id=world.project_id,
        tenant_id=world.tenant_id,
        config=_BatchRunConfig.from_snapshot({}),
        skip_fresh=False,
        session_factory=world.factory,
        dispatch=dispatch,
    )
    assert result.status == "skipped"
    dispatch.assert_not_called()
