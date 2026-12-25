"""Compare what a branch showed with what Main shows after its merge.

Shared by the sacred acceptance suite (``backend/tests/acceptance/branches``),
which captures views through the HTTP endpoints, and by the post-merge
verification every real merge runs (``merge_verification``), which captures a
bounded sample through the same read functions. ``Normalizer`` rewrites values
only where a merge legitimately changes them:

- the owner label (``project_branch_id``) is dropped: after a layered merge a
  merged row keeps its branch label and is Main by membership;
- a copy-on-write working copy's id becomes the Main id it lands in, and a
  relationship's ``raw_*_entity_id`` (the stored endpoint behind a working
  copy) is dropped when it names the same Main row;
- request timings (``elapsed_ms``) are dropped;
- an entity edited by copy-on-write lands in its Main row with the merge's
  time (``merge_layered_recheck`` sets ``updated_at = now()`` so change
  feeds see it), where the branch showed its working copy's times. Its
  ``created_at``/``updated_at``, its profile ``freshness``, its entity type's
  ``latest_at`` and its position in time-ordered lists are not compared; its
  content is;
- the branch view's ``property_provenance_summary_status`` is dropped when it
  is ``unavailable_profile_refresh``: a branch reading a Main entity whose
  profile it refreshed reports the summary as unavailable (a branch-read gap),
  and Main must still not report it.

``LIBRARY_FRESHNESS_KEYS`` (``last_materialized_at``, ``staleness``) are
dropped unless a caller compares Library freshness on purpose. Nothing else is
rewritten: a changed count, name, value, order or timestamp is a difference the
owner of the data would see.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
#: Owner labels and timings are not content.
DROPPED_KEYS = frozenset({"project_branch_id", "elapsed_ms"})
#: A branch read of a relationship to a working copy names the copy and keeps
#: the stored Main endpoint as ``raw_*``; both are the same Main row once the
#: copy id is mapped to it.
_RAW_ENDPOINTS = {"raw_from_entity_id": "from_entity_id", "raw_to_entity_id": "to_entity_id"}
_STAMPED_KEYS = frozenset({"created_at", "updated_at", "freshness"})
_SUMMARY_STATUS = "property_provenance_summary_status"
_BRANCH_SUMMARY_GAP = "unavailable_profile_refresh"
LIBRARY_FRESHNESS_KEYS = frozenset({"last_materialized_at", "staleness"})


@dataclass(frozen=True)
class Normalizer:
    logical_ids: dict[str, str]
    #: Main ids of entities a copy-on-write edit landed in, and their types.
    stamped_ids: frozenset[str] = frozenset()
    stamped_types: frozenset[str] = frozenset()
    dropped: frozenset[str] = DROPPED_KEYS
    #: Reading as the branch (see ``_BRANCH_SUMMARY_GAP``).
    branch: bool = False

    def __call__(self, value: Any) -> Any:
        if isinstance(value, dict):
            return self._object(value)
        if isinstance(value, list):
            items = [self(item) for item in value]
            # A stamped row's position follows the merge's time, not the branch's.
            return [item for item in items if not self._stamped(item)] + [
                item for item in items if self._stamped(item)
            ]
        if isinstance(value, str):
            return _UUID.sub(lambda found: self.logical_ids.get(found[0], found[0]), value)
        return value

    def _object(self, value: dict[str, Any]) -> dict[str, Any]:
        normalized = {key: self(item) for key, item in value.items() if key not in self.dropped}
        for raw, endpoint in _RAW_ENDPOINTS.items():
            if raw in normalized and normalized[raw] == normalized.get(endpoint):
                del normalized[raw]
        if self.branch and normalized.get(_SUMMARY_STATUS) == _BRANCH_SUMMARY_GAP:
            del normalized[_SUMMARY_STATUS]
        if self._stamped(normalized):
            normalized = {k: v for k, v in normalized.items() if k not in _STAMPED_KEYS}
        if normalized.get("name") in self.stamped_types and "latest_at" in normalized:
            normalized = {k: v for k, v in normalized.items() if k != "latest_at"}
        return normalized

    def _stamped(self, value: Any) -> bool:
        return isinstance(value, dict) and (
            value.get("id") in self.stamped_ids or value.get("entity_id") in self.stamped_ids
        )


def differences(branch: dict[str, Any], main: dict[str, Any], surfaces: list[str]) -> list[str]:
    """Readable leaf differences between two captured views, one line each.

    A surface missing from one side reads as ``<absent>``.
    """

    found: list[str] = []

    def walk(left: Any, right: Any, path: str) -> None:
        if type(left) is not type(right):
            found.append(f"{path}: branch={left!r:.200} main={right!r:.200}")
        elif isinstance(left, dict):
            for key in sorted(set(left) | set(right)):
                walk(left.get(key, "<absent>"), right.get(key, "<absent>"), f"{path}/{key}")
        elif isinstance(left, list) and len(left) != len(right):
            found.append(f"{path}: branch has {len(left)} items, main has {len(right)}")
        elif isinstance(left, list):
            for index, (a, b) in enumerate(zip(left, right)):
                walk(a, b, f"{path}[{index}]")
        elif left != right:
            found.append(f"{path}: branch={left!r:.200} main={right!r:.200}")

    for surface in surfaces:
        walk(branch.get(surface, "<absent>"), main.get(surface, "<absent>"), surface)
    return found


__all__ = ["DROPPED_KEYS", "LIBRARY_FRESHNESS_KEYS", "Normalizer", "differences"]
