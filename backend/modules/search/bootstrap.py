"""Idempotent OpenSearch index + alias bootstrap.

Called on app startup (or by an admin "rebuild search" button) to
make sure every asset-kind index exists with the current mapping
and that the unified alias points at all of them. Missing indexes
get created; existing indexes receive compatible mapping additions
so newly indexed fields are not rejected by ``dynamic: strict``.

Never raises on the indexer's behalf — callers (``lifespan``
startup, scheduled bootstrap checks) treat a single index failure
as "surface it in logs + keep going" so a transient OpenSearch
blip doesn't block the api from coming up.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from backend.modules.assets import AssetKind
from backend.modules.search.schemas import (
    ASSET_ALIAS,
    build_asset_mapping,
    index_name_for,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BootstrapResult:
    # Tuples (not lists) so ``frozen=True`` actually delivers
    # immutability — a frozen dataclass with list fields lets
    # callers silently mutate what looks like a pinned record.
    created: tuple[str, ...]
    already_existed: tuple[str, ...]
    failed: tuple[str, ...]
    alias_actions: tuple[str, ...]


def ensure_indices(client: Any) -> BootstrapResult:
    """Create every asset-kind index if absent, then make sure the
    unified alias points at all of them.

    ``client`` is the return value of
    ``backend.core.clients.search.get_search_client()`` — a real
    ``opensearchpy.OpenSearch`` at runtime, a ``MagicMock`` in
    tests. The function ONLY calls methods that both shapes
    support (``indices.exists``, ``indices.create``,
    ``indices.update_aliases``).
    """
    created: list[str] = []
    already_existed: list[str] = []
    failed: list[str] = []

    for kind in AssetKind:
        name = index_name_for(kind)
        try:
            if client.indices.exists(index=name):
                client.indices.put_mapping(
                    index=name,
                    body={"properties": build_asset_mapping(kind)["mappings"]["properties"]},
                )
                already_existed.append(name)
                continue
            client.indices.create(index=name, body=build_asset_mapping(kind))
            created.append(name)
        except Exception as exc:  # noqa: BLE001 — bootstrap is fail-open per index
            logger.warning("Failed to create index %s: %s", name, exc)
            failed.append(name)

    # Only reconcile the alias when we actually have at least one
    # live index — otherwise update_aliases gets called against a
    # fully-dead cluster, the failure is swallowed, and the admin
    # UI sees a confusing "failed: …" line with no clear root
    # cause. Better to skip cleanly.
    if created or already_existed:
        alias_actions = refresh_alias(client)
    else:
        alias_actions = ["skipped: no live indexes"]

    return BootstrapResult(
        created=tuple(created),
        already_existed=tuple(already_existed),
        failed=tuple(failed),
        alias_actions=tuple(alias_actions),
    )


def refresh_alias(client: Any) -> list[str]:
    """Reconcile the unified alias against the current set of
    per-kind indexes. Returns a list of human-readable actions
    (``added <index>``, ``kept <index>``, ``removed <index>``) for
    logging + admin UI display.

    Fail-open on an update error — the indexes are usable without
    the alias, just less convenient for cross-kind queries. The
    indexer PRs target the concrete per-kind index so they're
    unaffected by a missing alias.
    """
    actions: list[str] = []
    desired = {index_name_for(kind) for kind in AssetKind}

    current: set[str] = set()
    try:
        if client.indices.exists_alias(name=ASSET_ALIAS):
            # get_alias returns ``{index_name: {"aliases": {alias: {}}}}``
            existing = client.indices.get_alias(name=ASSET_ALIAS)
            current = set(existing.keys())
    except Exception as exc:  # noqa: BLE001 — tolerate missing alias
        logger.debug("Alias probe failed (treating as empty): %s", exc)

    add_actions = [{"add": {"index": name, "alias": ASSET_ALIAS}} for name in desired - current]
    remove_actions = [
        {"remove": {"index": name, "alias": ASSET_ALIAS}} for name in current - desired
    ]
    if not add_actions and not remove_actions:
        for name in desired & current:
            actions.append(f"kept {name}")
        return actions

    try:
        client.indices.update_aliases(body={"actions": add_actions + remove_actions})
    except Exception as exc:  # noqa: BLE001
        logger.warning("Alias update failed: %s", exc)
        actions.append(f"failed: {exc}")
        return actions

    for name in desired - current:
        actions.append(f"added {name}")
    for name in current - desired:
        actions.append(f"removed {name}")
    for name in desired & current:
        actions.append(f"kept {name}")
    return actions


__all__ = ["BootstrapResult", "ensure_indices", "refresh_alias"]
