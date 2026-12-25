"""Shared constants and in-process caches for packed binary render artifacts."""

from __future__ import annotations

from typing import Any

from backend.core.network.projections.windows.space import (
    GEO_LAT_MAX,
    GEO_LAT_MIN,
    GEO_LON_MAX,
    GEO_LON_MIN,
)

NETWORK_GRAPH_BINARY_MAGIC = b"LDGNGP1\0"
# v6 -> v7: every edge now carries ``edge_evidence_class`` (0 = model-inferred,
# 1 = source-backed). The format token is interpolated into every blob key, so
# the bump invalidates every warm relational artifact fleet-wide and each one
# is rebuilt on first request. That cost is accepted deliberately: a stale v6
# blob has no evidence array at all, so a map served from one would draw every
# inferred link exactly like a source-backed one. A map that is confidently
# wrong about provenance is worse than a cold cache.
#
# v7 -> v8: a GEOGRAPHIC artifact now carries ``node_z``, the ground height
# under each mark in metres above sea level, NaN where it is unknown. Same
# reasoning for bumping rather than tolerating: a stale v7 blob has no such
# array, and a client that has learned to lift marks onto the terrain would
# read one as "every facility's elevation is unknown" and draw the whole map
# flat -- which is the bug this array exists to fix, served from a cache and
# indistinguishable from a deployment that simply has no terrain source. The
# array is absent from relational artifacts entirely, so a decoder must read
# the header's ``arrays`` list rather than assume a fixed order.
# v10 excludes operation-restricted records from shared metrics and geographic totals.
NETWORK_GRAPH_BINARY_FORMAT = "lodge.network_projection.binary.v10"
NETWORK_GRAPH_BINARY_CONTENT_TYPE = "application/octet-stream"
NETWORK_GRAPH_BINARY_METADATA_KEY = "binary_render_artifact"
NETWORK_GRAPH_BINARY_SLIM_METADATA_KEY = "binary_render_artifact_slim"
NETWORK_GRAPH_BINARY_OVERVIEW_METADATA_KEY = "binary_render_artifact_overview"
NETWORK_GRAPH_BINARY_IDS_METADATA_KEY = "binary_render_artifact_ids"
NETWORK_GRAPH_BINARY_WINDOW_METADATA_KEY = "binary_render_windows"
# Full-projection artifacts that carry a colour property. A separate block
# rather than suffixed top-level keys: these are the only artifact entries that
# multiply with the ontology's vocabulary, so they need a cap of their own, and
# capping them means being able to enumerate exactly them.
NETWORK_GRAPH_BINARY_COLOR_METADATA_KEY = "binary_render_colors"
NETWORK_GRAPH_BINARY_OVERVIEW_EDGE_COUNT = 12_000
# Header key for the colour block a request asked for. It lives here rather
# than beside the encoder because the packer writes it and the encoder builds
# it, and those two modules cannot import each other.
COLOR_PROPERTY_HEADER_KEY = "color_property"
_WINDOW_MEMORY_CACHE_MAX_ITEMS = 8
_WINDOW_PAYLOAD_MEMORY_CACHE: dict[str, tuple[bytes, dict[str, Any]]] = {}

# How many window artifacts one projection may keep. Relational windows are
# bounded by a handful of prewarm budgets, but a geographic window is keyed on
# its viewport, so panning mints a new entry per distinct box. That dict lives
# in a JSONB column read and rewritten on every graph GET, so it needs a hard
# ceiling; the oldest entry is evicted and its blob deleted with it.
_WINDOW_METADATA_MAX_ENTRIES = 32

# How many colour-carrying FULL artifacts one projection may keep. A full
# artifact is the largest blob this cache holds and there is one per (property,
# label mode), so an ontology with fifty declared properties would otherwise
# accumulate fifty of them against a single projection. Eight covers switching
# back and forth between the handful of properties an operator actually reads a
# map by; the ninth evicts the least recently built, blob included.
_COLOR_ARTIFACT_METADATA_MAX_ENTRIES = 8

# The one geographic artifact a projection recompute produces on its own: the
# whole world at the pane's default node budget, with labels, no colour and no
# filters. It is exactly the first request a geographic pane makes
# (``GEO_WORLD_BOUNDS`` and ``DEFAULT_NETWORK_NODE_WINDOW`` on the frontend), so
# a fresh projection means the map's bytes already exist for every project small
# enough to ship whole. Viewport windows only exist for projects that are not.
GEO_WORLD_BBOX: tuple[float, float, float, float] = (
    GEO_LON_MIN,
    GEO_LAT_MIN,
    GEO_LON_MAX,
    GEO_LAT_MAX,
)
# Both budgets are part of the artifact key and mirror the frontend's request:
# ``DEFAULT_NETWORK_NODE_WINDOW`` (``GPU_RENDER_MAX_NODES``) and
# ``edgeWindowForNodeBudget`` of it, both in network-window.ts.
GEO_WORLD_WINDOW_MAX_NODES = 100_000
GEO_WORLD_WINDOW_MAX_EDGES = 200_000
