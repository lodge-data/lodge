"""Upstream-link validation for typed managed-pipeline node wiring."""

from __future__ import annotations

from collections.abc import Sequence

from sqlmodel import Session

import backend.modules.managed_pipelines.typed_io.bindings as _bindings
from backend.models.pipelines.enums import ManagedPipelineNodeType
from backend.models.pipelines.schemas import ManagedPipelineNodeSpec
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.typed_io.common import (
    CONTEXT_UPSTREAM_KEY,
    DOWNSTREAM_CONSUMER_KINDS,
    PRIMITIVE_ASSET_BUNDLE,
    UPSTREAM_KEY,
    UPSTREAM_OUTPUT_ROLE_KEY,
    UPSTREAM_PRODUCER_KINDS,
    UpstreamLinkError,
)
from backend.modules.managed_pipelines.typed_io.service import declared_inputs, declared_output

_input_bindings = _bindings.input_bindings
_upstream_node_keys = _bindings.upstream_node_keys


def validate_upstream_link(
    session: Session,
    *,
    downstream: ManagedPipelineNodeSpec,
    upstream: ManagedPipelineNodeSpec,
    project: Project,
) -> None:
    """Assert that ``upstream``'s declared output is consumed by ``downstream``.

    Compatibility rules:

    * ``upstream.node_type`` must be in :data:`UPSTREAM_PRODUCER_KINDS`.
    * The upstream's declared output ``asset_kind`` must match at least
      one of the downstream's declared input ``asset_kind`` slots.
    * When the upstream has a concrete ``asset_id`` (i.e. not a
      connector-style fan-out), at least one of the downstream's inputs
      must match the same ``asset_id``.

    The connector case is loosened on purpose: a connector_sync can
    produce many primitive assets and the exact set is only known after
    the sync runs. The link still asserts the *kind* alignment and
    triggers the dependency-edge add in the service layer.
    """
    if upstream.node_type not in UPSTREAM_PRODUCER_KINDS:
        raise UpstreamLinkError(
            f"node {downstream.node_key!r} upstream_node_key points at "
            f"{upstream.node_key!r}, whose node_type {upstream.node_type!r} cannot "
            "be wired as a typed upstream (supported: "
            f"{', '.join(sorted(UPSTREAM_PRODUCER_KINDS))})"
        )
    if downstream.node_type not in DOWNSTREAM_CONSUMER_KINDS:
        raise UpstreamLinkError(
            f"node {downstream.node_key!r} of type {downstream.node_type!r} does not "
            "support upstream_node_key"
        )

    upstream_out = declared_output(session, upstream, project)
    if upstream_out is None:
        raise UpstreamLinkError(
            f"upstream node {upstream.node_key!r} has no declared output to wire"
        )

    requested_role = str((downstream.config or {}).get(UPSTREAM_OUTPUT_ROLE_KEY) or "").strip()
    if (
        upstream.node_type == ManagedPipelineNodeType.AGENT_RUN.value
        and requested_role
        and upstream_out.role != requested_role
    ):
        offered_role = upstream_out.role or "(none)"
        raise UpstreamLinkError(
            f"node {downstream.node_key!r} requests upstream output role "
            f"{requested_role!r}, but upstream {upstream.node_key!r} declares "
            f"{offered_role!r}"
        )

    downstream_inputs = declared_inputs(session, downstream, project)
    if not downstream_inputs:
        if downstream.node_type == ManagedPipelineNodeType.CONNECTOR_SYNC.value:
            # Connector fan-out steps may be intentionally sequenced after
            # another step without consuming a primitive asset. For example,
            # iCloud Contacts can wait for a prior evidence-gathering connector
            # even though iCloud has no runtime input field. Concrete
            # connector handoffs still declare ``input_bindings`` and
            # take the typed path below.
            return
        raise UpstreamLinkError(
            f"node {downstream.node_key!r} declares no compatible typed inputs; the "
            "bound transform, connector, or mapping needs at least one before it "
            "can be wired"
        )

    matching_kinds = [
        d
        for d in downstream_inputs
        if _asset_kinds_compatible(upstream_out.asset_kind, d.asset_kind)
    ]
    if not matching_kinds:
        downstream_kinds = sorted({d.asset_kind for d in downstream_inputs})
        raise UpstreamLinkError(
            f"node {downstream.node_key!r} expects input of kind {downstream_kinds!r}, "
            f"but upstream {upstream.node_key!r} produces {upstream_out.asset_kind!r}"
        )

    if upstream_out.asset_id is None or any(d.asset_id is None for d in matching_kinds):
        # Connector fan-out and dynamic input slots skip the static
        # asset-id match; the dependency still enforces execution
        # order and runtime binding resolves the produced asset.
        return

    if not any(d.asset_id == upstream_out.asset_id for d in matching_kinds):
        downstream_ids = sorted(str(d.asset_id) for d in matching_kinds if d.asset_id is not None)
        raise UpstreamLinkError(
            f"node {downstream.node_key!r} does not consume asset "
            f"{upstream_out.asset_id} that upstream {upstream.node_key!r} produces. "
            f"Downstream inputs reference: {downstream_ids}. Update the bound "
            "transform or mapping so its input matches, or change the upstream link."
        )


def _asset_kinds_compatible(upstream_kind: str, downstream_kind: str) -> bool:
    if upstream_kind == downstream_kind:
        return True
    if upstream_kind == PRIMITIVE_ASSET_BUNDLE:
        return downstream_kind in {
            PRIMITIVE_ASSET_BUNDLE,
            AssetKind.DATATABLE.value,
            AssetKind.DOCUMENT.value,
        }
    if downstream_kind == PRIMITIVE_ASSET_BUNDLE:
        return upstream_kind in {
            PRIMITIVE_ASSET_BUNDLE,
            AssetKind.DATATABLE.value,
            AssetKind.DOCUMENT.value,
        }
    return False


def upstream_dependency_present(node: ManagedPipelineNodeSpec, upstream_key: str) -> bool:
    return any(dep.node_key == upstream_key for dep in node.dependencies or [])


def ensure_upstream_dependency(node: ManagedPipelineNodeSpec, upstream_key: str) -> None:
    """Mutate ``node.dependencies`` to include a required edge to ``upstream_key``.

    No-op when the dependency is already present. Added edges default to
    ``required=True`` and ``on_failure='stop_downstream'`` because the
    typed handoff makes the downstream meaningless without fresh
    upstream output. Callers that need a soft dependency can declare it
    explicitly before calling.
    """
    from backend.models.pipelines.schemas import ManagedPipelineDependencySpec

    if upstream_dependency_present(node, upstream_key):
        return
    node.dependencies = [
        *(node.dependencies or []),
        ManagedPipelineDependencySpec(node_key=upstream_key),
    ]


def iter_upstream_links(
    nodes: Sequence[ManagedPipelineNodeSpec],
) -> list[tuple[ManagedPipelineNodeSpec, str]]:
    """Yield (node, upstream_node_key) for every node that declares one.

    Supports the legacy single ``upstream_node_key`` field, a model
    step's ``context_upstream_node_key``, the ``upstream_node_keys``
    fan-in list, and ``input_bindings`` entries that name an upstream
    node for a specific input slot.
    """
    out: list[tuple[ManagedPipelineNodeSpec, str]] = []
    for node in nodes:
        config = node.config or {}
        raw = config.get(UPSTREAM_KEY)
        if raw is not None:
            if not isinstance(raw, str) or not raw.strip():
                raise UpstreamLinkError(
                    f"node {node.node_key!r} has invalid upstream_node_key (must be a "
                    "non-empty string)"
                )
            out.append((node, raw.strip()))

        raw_context = config.get(CONTEXT_UPSTREAM_KEY)
        if raw_context not in (None, ""):
            if not isinstance(raw_context, str) or not raw_context.strip():
                raise UpstreamLinkError(
                    f"node {node.node_key!r} has invalid {CONTEXT_UPSTREAM_KEY} (must be a "
                    "non-empty string)"
                )
            out.append((node, raw_context.strip()))

        for upstream_key in _upstream_node_keys(config, node_key=node.node_key):
            out.append((node, upstream_key))

        for binding in _input_bindings(config, node_key=node.node_key):
            raw_key = binding.get("upstream_node_key")
            if raw_key is None:
                continue
            if not isinstance(raw_key, str) or not raw_key.strip():
                raise UpstreamLinkError(
                    f"node {node.node_key!r} has invalid input_bindings upstream_node_key "
                    "(must be a non-empty string)"
                )
            out.append((node, raw_key.strip()))
    return out


__all__ = [
    "ensure_upstream_dependency",
    "iter_upstream_links",
    "upstream_dependency_present",
    "validate_upstream_link",
]
