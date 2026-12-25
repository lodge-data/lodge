from __future__ import annotations

import hashlib
import hmac
import time
import uuid
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from backend.core.connectors.security.crypto import encrypt_string
from backend.models.pipelines import ManagedPipelineExternalTriggerCredential
from backend.modules.managed_pipelines import upstream_rows
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.external_triggers import (
    check_external_trigger_rate_limit,
    verify_external_signature,
)
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.trigger_bindings import (
    resolve_trigger_bindings,
    resolve_upstream_bindings,
    schema_declares_path,
    trigger_binding_paths,
)


def test_signature_contract_accepts_canonical_hmac_and_rejects_tampering() -> None:
    secret = "lodge_ext_test-secret"
    timestamp = str(int(time.time()))
    event_id = "breakdown-123"
    body = b'{"truck_id":"a0000149-0000-4000-9000-000000000149"}'
    signature = hmac.new(
        secret.encode(),
        timestamp.encode() + b"." + event_id.encode() + b"." + body,
        hashlib.sha256,
    ).hexdigest()
    credential = ManagedPipelineExternalTriggerCredential(
        trigger_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        secret_encrypted=encrypt_string(secret),
        secret_hint="secret",
    )

    verify_external_signature(
        credential,
        timestamp=timestamp,
        event_id=event_id,
        body=body,
        signature=f"v1={signature}",
    )

    with pytest.raises(ManagedPipelineValidationError, match="signature"):
        verify_external_signature(
            credential,
            timestamp=timestamp,
            event_id=event_id,
            body=body + b" ",
            signature=f"v1={signature}",
        )
    with pytest.raises(ManagedPipelineValidationError, match="replay window"):
        verify_external_signature(
            credential,
            timestamp=timestamp,
            event_id=event_id,
            body=body,
            signature=f"v1={signature}",
            now=float(timestamp) + 301,
        )


def test_trigger_bindings_resolve_nested_payload_values_without_string_templates() -> None:
    node = ExecutionNode(
        node_key="report_breakdown",
        node_type="operation_propose",
        config={
            "target_entity_id": {"$trigger": "truck.id"},
            "parameters": {"reason": {"$trigger": "reason"}},
        },
        dependencies=[],
        enabled=True,
    )

    resolved = resolve_trigger_bindings(
        node,
        {
            "external_trigger_payload": {
                "truck": {"id": "a0000149-0000-4000-9000-000000000149"},
                "reason": "engine fault",
            }
        },
    )

    assert resolved.config["target_entity_id"] == "a0000149-0000-4000-9000-000000000149"
    assert resolved.config["parameters"] == {"reason": "engine fault"}
    assert trigger_binding_paths(node.config) == {"truck.id", "reason"}


def test_payload_schema_path_validation_is_explicit() -> None:
    schema = {
        "type": "object",
        "properties": {
            "truck": {
                "type": "object",
                "properties": {"id": {"type": "string", "format": "uuid"}},
            }
        },
    }
    assert schema_declares_path(schema, "truck.id") is True
    assert schema_declares_path(schema, "truck.name") is False


def test_upstream_binding_requires_one_selected_value(monkeypatch) -> None:
    # The stand-in node belongs to no stored run whose access could be checked.
    monkeypatch.setattr(upstream_rows, "_node_reader", lambda session, _node: nullcontext(session))
    monkeypatch.setattr(upstream_rows, "_require_snapshot", lambda *_args: None)

    class RunNode:
        output_assets = [
            {
                "role": "ontology_entities",
                "rows": [{"entity_id": "a0000149-0000-4000-9000-000000000149"}],
            }
        ]

    node = ExecutionNode(
        node_key="dispatch",
        node_type="operation_propose",
        config={
            "parameters": {
                "replacement_truck": {
                    "$upstream": {"node_key": "select_replacement", "field": "entity_id"}
                }
            }
        },
        dependencies=[{"node_key": "select_replacement"}],
        enabled=True,
    )
    resolved = resolve_upstream_bindings(
        node,
        {"select_replacement": RunNode()},
        session=None,
        project_id=uuid.uuid4(),
        tenant_id=None,
    )
    assert resolved.config["parameters"]["replacement_truck"] == (
        "a0000149-0000-4000-9000-000000000149"
    )

    RunNode.output_assets[0]["rows"].append({"entity_id": str(uuid.uuid4())})
    with pytest.raises(ManagedPipelineValidationError, match="exactly one value"):
        resolve_upstream_bindings(
            node,
            {"select_replacement": RunNode()},
            session=None,
            project_id=uuid.uuid4(),
            tenant_id=None,
        )


def test_external_trigger_rate_limit_is_scoped_per_trigger() -> None:
    class FakeRedis:
        def __init__(self) -> None:
            self.counts: dict[str, int] = {}
            self.commands: list[tuple[str, str | int]] = []

        def pipeline(self, transaction: bool = False):
            del transaction
            self.commands = []
            return self

        def incr(self, key: str) -> None:
            self.commands.append(("incr", key))

        def expire(self, key: str, seconds: int) -> None:
            self.commands.append(("expire", key))

        def execute(self) -> list[int | bool]:
            key = str(self.commands[0][1])
            self.counts[key] = self.counts.get(key, 0) + 1
            return [self.counts[key], True]

    redis = FakeRedis()
    trigger_id = uuid.uuid4()
    assert check_external_trigger_rate_limit(trigger_id, 1, now=120.0, redis_client=redis)[0]
    assert not check_external_trigger_rate_limit(trigger_id, 1, now=120.0, redis_client=redis)[0]
    assert check_external_trigger_rate_limit(uuid.uuid4(), 1, now=120.0, redis_client=redis)[0]


def test_dispatch_ready_node_resolves_trigger_bindings_before_running(monkeypatch) -> None:
    """Regression: the run dispatcher must resolve $trigger/$upstream bindings in
    a node's config before the node executes. The resolver functions existed and
    were unit-tested in isolation, but ``_dispatch_ready_node`` never called them,
    so every webhook-triggered node saw the raw ``{"$trigger": ...}`` marker
    instead of the payload value (identity lookups silently matched nothing)."""
    from backend.modules.managed_pipelines.graph.execution import ExecutionNode
    from backend.modules.managed_pipelines.runs import node_dispatch
    from backend.modules.managed_pipelines.runtime import snapshot_capture

    node = ExecutionNode(
        node_key="find_oos_aircraft",
        node_type="ontology_query",
        config={
            "entity_types": ["aircraft"],
            "identity_filter": {"field": "tail_number", "value": {"$trigger": "tail_number"}},
        },
        dependencies=[],
        enabled=True,
    )

    run_id = uuid.uuid4()

    class _Run:
        definition_id = uuid.uuid4()
        input_fingerprints = {"external_trigger_payload": {"tail_number": "N560NG"}}

    class _RunNode:
        def __init__(self) -> None:
            self.run_id = run_id

    class _Session:
        def get(self, model, key):  # noqa: ANN001 - test stub
            return _Run()

    captured: dict[str, ExecutionNode] = {}

    def _fake_dispatch_by_type(session, *, definition_node, **kwargs):  # noqa: ANN001
        captured["node"] = definition_node

    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node_by_type", _fake_dispatch_by_type)

    # Sealing access evidence and placing outputs need a stored run.
    monkeypatch.setattr(node_dispatch, "step_destination", lambda *_args: nullcontext())
    monkeypatch.setattr(snapshot_capture, "seal_node_inputs", lambda _session, **_context: None)
    monkeypatch.setattr(node_dispatch, "_seal_or_hold", lambda _session, _context: None)

    node_dispatch._dispatch_ready_node(
        _Session(),
        project=SimpleNamespace(id=uuid.uuid4(), tenant_id=None),
        definition_node=node,
        run_node=_RunNode(),
        run_nodes={},
        ordered_nodes=[node],
        actor_id=None,
        now=None,
    )

    resolved = captured["node"]
    assert resolved.config["identity_filter"]["value"] == "N560NG"
