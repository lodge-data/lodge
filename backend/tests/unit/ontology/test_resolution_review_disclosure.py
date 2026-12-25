"""Committed action receipts handle only purpose-specific original-result refusals."""

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from backend.api.admin_entity import resolution_activation
from backend.api.admin_entity import resolution_review_disclosure as disclosure
from backend.modules.ontology.identity_resolution import IdentityResolutionError
from backend.modules.ontology.identity_resolution.model_result_errors import ModelResultWithheld

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("action", ["accept", "reject", "specialize"])
def test_committed_receipt_contains_only_the_authorized_action_identity(monkeypatch, action):
    def deny(*_a, **_kw):
        raise ModelResultWithheld(403, "Complete private original-source diagnostics")

    monkeypatch.setattr(disclosure, "require_decision_model_reads", deny)
    identifier = uuid.uuid4()
    result = disclosure.committed_review_receipt(
        None, SimpleNamespace(id=identifier), user=None, action=action
    )
    assert result.model_dump(mode="json") == {
        "type": "committed_action",
        "decision_id": str(identifier),
        "action": action,
        "results_withheld": True,
    }


@pytest.mark.parametrize("error", [HTTPException(403, "unrelated"), ValueError("unexpected")])
def test_unrelated_failures_are_not_reported_as_success(monkeypatch, error):
    def fail(*_a, **_kw):
        raise error

    monkeypatch.setattr(disclosure, "require_decision_model_reads", fail)
    with pytest.raises(type(error)) as raised:
        disclosure.committed_review_receipt(
            None, SimpleNamespace(id=uuid.uuid4()), user=None, action="accept"
        )
    assert raised.value is error


def test_fully_readable_result_keeps_the_existing_response_path(monkeypatch):
    monkeypatch.setattr(disclosure, "require_decision_model_reads", lambda *_a, **_kw: None)
    assert (
        disclosure.committed_review_receipt(
            None, SimpleNamespace(id=uuid.uuid4()), user=None, action="reject"
        )
        is None
    )


def test_review_activation_preserves_the_complete_persisted_error(monkeypatch):
    message = "Complete activation failure evidence " * 60
    revision = SimpleNamespace(id=uuid.uuid4(), metadata_json={})
    monkeypatch.setattr(
        resolution_activation, "create_entity_graph_revision", lambda *_a, **_k: revision
    )

    def failed(*_a, **_kw):
        raise IdentityResolutionError(message)

    monkeypatch.setattr(resolution_activation, "activate_entity_graph_revision", failed)
    session = Mock()
    resolution_activation._activate_decision_revision(
        session,
        tenant_id=None,
        project_id=uuid.uuid4(),
        decision_id=uuid.uuid4(),
        actor_id=None,
        label="Reviewed action",
    )
    assert revision.metadata_json["activation_error"] == message
    session.add.assert_called_once_with(revision)
    session.flush.assert_called_once()
