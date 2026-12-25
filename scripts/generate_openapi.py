#!/usr/bin/env python3
"""Generate Lodge OpenAPI documents from the live FastAPI route graph.

Surfaces:
- ``public``: reviewed customer OpenAPI surface written to
  ``docs/public-openapi.json`` (feeds ``sdks/generated/``).
- ``published``: filtered external docs reference written to
  ``docs/openapi.json`` (served on docs.lodgelabs.ai).
- ``full``: unfiltered ``app.openapi()`` schema (requires ``--out`` or writes
  to ``docs/openapi.json`` when explicitly requested).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

PUBLIC_INFO_DESCRIPTION = (
    "Lodge is an operational data platform. The HTTP API is the same surface "
    "the web UI consumes. External integrations authenticate with an API key "
    "(`Authorization: Bearer exk_...`, issued from the admin panel) or a "
    "session cookie (browser flow). This reference covers the endpoints Lodge "
    "supports for external integration; see the API guides on this site for "
    "authentication, errors, rate limits, and webhooks."
)


def _ensure_min_env() -> None:
    """Fill required env vars with safe placeholders so importing the FastAPI
    app in a codegen context doesn't fail on prod-only validators."""
    os.environ.setdefault(
        "LODGE_SECRET_KEY",
        "openapi-generation-secret-key-not-for-prod-use-only-codegen",
    )
    os.environ.setdefault(
        "DATABASE_URL", "postgresql://placeholder:placeholder@127.0.0.1:1/placeholder"
    )
    os.environ.setdefault("REDIS_URL", "redis://placeholder:1/0")


def _collect_refs(node: Any, refs: list[str]) -> None:
    """Append every ``#/components/...`` ref reachable from ``node``."""
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            ref = current.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/components/"):
                refs.append(ref)
                continue
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)


def filter_published(schema: dict[str, Any]) -> dict[str, Any]:
    """Keep only published docs paths and transitively prune unreferenced components."""
    from backend.core.observability.openapi import path_is_published

    published = dict(schema)
    info = dict(published.get("info", {}))
    info["description"] = PUBLIC_INFO_DESCRIPTION
    published["info"] = info
    published["paths"] = {
        path: ops for path, ops in schema.get("paths", {}).items() if path_is_published(path)
    }

    components = schema.get("components", {})
    kept: dict[str, dict[str, Any]] = {}
    worklist: list[str] = []
    _collect_refs(published["paths"], worklist)
    resolved: set[str] = set()
    while worklist:
        ref = worklist.pop()
        if ref in resolved:
            continue
        resolved.add(ref)
        _, _, section, name = ref.split("/", 3)
        entry = components.get(section, {}).get(name)
        if entry is None:
            continue
        kept.setdefault(section, {})[name] = entry
        _collect_refs(entry, worklist)
    if "securitySchemes" in components:
        kept["securitySchemes"] = components["securitySchemes"]
    published["components"] = kept
    return published


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--surface",
        choices=("full", "published", "public"),
        default="full",
        help="OpenAPI surface to export (default: full).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help=(
            "Output path (defaults to docs/public-openapi.json for public, "
            "docs/openapi.json for published/full)."
        ),
    )
    args = parser.parse_args()

    out_path = args.out
    if out_path is None:
        if args.surface == "public":
            out_path = repo_root / "docs" / "public-openapi.json"
        else:
            out_path = repo_root / "docs" / "openapi.json"

    _ensure_min_env()
    sys.path.insert(0, str(repo_root))
    from backend.main import app  # noqa: E402 — env must be set first

    spec = app.openapi()
    if args.surface == "public":
        from backend.api.public_openapi import build_public_openapi  # noqa: E402

        spec = build_public_openapi(spec)
    elif args.surface == "published":
        spec = filter_published(spec)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(spec, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    try:
        display_path = out_path.relative_to(repo_root)
    except ValueError:
        display_path = out_path
    print(
        f"Wrote {display_path} "
        f"({out_path.stat().st_size:,} bytes, "
        f"{len(spec.get('paths', {}))} paths, "
        f"{len(spec.get('components', {}).get('schemas', {}))} schemas)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
