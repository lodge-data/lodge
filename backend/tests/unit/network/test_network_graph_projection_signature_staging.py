from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import backend.core.network.projections.sql.signatures as signatures


class _SignatureSession:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> Any:
        self.statements.append(str(statement))
        return _SignatureResult()


class _SignatureResult:
    def one(self) -> tuple[int, datetime]:
        return (3, datetime(2026, 1, 1, tzinfo=UTC))


def test_writable_projection_signature_uses_staged_entities(
    monkeypatch,
) -> None:
    session = _SignatureSession()
    staged_params: list[dict[str, object]] = []

    monkeypatch.setattr(
        signatures,
        "revision_has_canonical_overrides",
        lambda *args, **kwargs: False,
    )
    monkeypatch.setattr(signatures, "_transaction_is_read_only", lambda _session: False)
    monkeypatch.setattr(
        signatures,
        "prepare_projection_entity_stage",
        lambda _session, params: staged_params.append(params),
    )

    state = signatures.projection_relationship_signature_state(
        session,  # type: ignore[arg-type]
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        entity_types=("person", "trial"),
        excluded_entity_types=(),
        excluded_entity_type_prefixes=(),
        active_revision_id=None,
        affected_only=False,
    )

    assert state.relationship_count == 3
    assert len(staged_params) == 1
    assert staged_params[0]["affected_only"] is False
    assert any(
        "CREATE TEMP TABLE network_graph_projection_affected_entities" in statement
        for statement in session.statements
    )
    assert any(
        "network_graph_projection_entities_stage" in statement
        for statement in session.statements
    )
    assert all("JOIN entities source_entity" not in statement for statement in session.statements)


def test_writable_projection_signature_stages_revision_memberships_before_entities(
    monkeypatch,
) -> None:
    session = _SignatureSession()
    stage_order: list[str] = []

    monkeypatch.setattr(
        signatures,
        "revision_has_canonical_overrides",
        lambda *args, **kwargs: True,
    )
    monkeypatch.setattr(signatures, "_transaction_is_read_only", lambda _session: False)
    monkeypatch.setattr(
        signatures,
        "prepare_projection_membership_stage",
        lambda _session, _revision_id: stage_order.append("memberships"),
    )
    monkeypatch.setattr(
        signatures,
        "prepare_projection_entity_stage",
        lambda _session, _params: stage_order.append("entities"),
    )

    state = signatures.projection_relationship_signature_state(
        session,  # type: ignore[arg-type]
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        entity_types=("person", "trial"),
        excluded_entity_types=(),
        excluded_entity_type_prefixes=(),
        active_revision_id=uuid.uuid4(),
        affected_only=False,
    )

    assert state.relationship_count == 3
    assert stage_order == ["memberships", "entities"]


def test_writable_projection_signature_stages_empty_revision_memberships_before_entities(
    monkeypatch,
) -> None:
    session = _SignatureSession()
    stage_order: list[str] = []

    monkeypatch.setattr(
        signatures,
        "revision_has_canonical_overrides",
        lambda *args, **kwargs: False,
    )
    monkeypatch.setattr(signatures, "_transaction_is_read_only", lambda _session: False)
    monkeypatch.setattr(
        signatures,
        "prepare_projection_membership_stage",
        lambda _session, _revision_id: stage_order.append("memberships"),
    )
    monkeypatch.setattr(
        signatures,
        "prepare_projection_entity_stage",
        lambda _session, _params: stage_order.append("entities"),
    )

    state = signatures.projection_relationship_signature_state(
        session,  # type: ignore[arg-type]
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        entity_types=("person", "trial"),
        excluded_entity_types=(),
        excluded_entity_type_prefixes=(),
        active_revision_id=uuid.uuid4(),
        affected_only=False,
    )

    assert state.relationship_count == 3
    assert stage_order == ["memberships", "entities"]
