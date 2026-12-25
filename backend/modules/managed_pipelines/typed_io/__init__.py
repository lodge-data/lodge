"""Typed managed-pipeline input/output compatibility helpers."""

from __future__ import annotations

from backend.modules.managed_pipelines.typed_io.common import (
    UPSTREAM_KEY,
    UPSTREAM_KEYS,
    UPSTREAM_OUTPUT_ROLE_KEY,
    UPSTREAM_PRODUCER_KINDS,
    WRITEBACK_DELIVERABLE_KINDS,
    UpstreamLinkError,
)
from backend.modules.managed_pipelines.typed_io.links import (
    ensure_upstream_dependency,
    iter_upstream_links,
    upstream_dependency_present,
    validate_upstream_link,
)
from backend.modules.managed_pipelines.typed_io.service import (
    DOWNSTREAM_CONSUMER_KINDS,
    INPUT_BINDINGS_KEY,
    PRIMITIVE_ASSET_BUNDLE,
    DeclaredAsset,
    declared_inputs,
    declared_output,
)

__all__ = [
    "DOWNSTREAM_CONSUMER_KINDS",
    "DeclaredAsset",
    "INPUT_BINDINGS_KEY",
    "PRIMITIVE_ASSET_BUNDLE",
    "UPSTREAM_KEY",
    "UPSTREAM_OUTPUT_ROLE_KEY",
    "UPSTREAM_KEYS",
    "UPSTREAM_PRODUCER_KINDS",
    "UpstreamLinkError",
    "WRITEBACK_DELIVERABLE_KINDS",
    "declared_inputs",
    "declared_output",
    "ensure_upstream_dependency",
    "iter_upstream_links",
    "upstream_dependency_present",
    "validate_upstream_link",
]
