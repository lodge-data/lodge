"""Keep copied pipeline triggers scoped to the steps included in the copy."""

from collections import defaultdict
from typing import Any

from backend.models.pipelines import ManagedPipelineNode, ManagedPipelineTrigger


def scoped_triggers(
    triggers: list[ManagedPipelineTrigger],
    nodes: list[ManagedPipelineNode],
    dropped: set[str],
) -> list[tuple[ManagedPipelineTrigger, dict[str, Any] | None]]:
    """Each trigger with the config it copies as, leaving out triggers left with nothing to run.

    ``nodes`` are all the pipeline's steps, the dropped connector steps included.
    """
    if not dropped:
        return [(trigger, trigger.config) for trigger in triggers]
    successors: defaultdict[str, list[str]] = defaultdict(list)
    for node in nodes:
        for dependency in node.dependencies or []:
            successors[str(dependency["node_key"])].append(node.node_key)
    sync_steps = _sync_steps(nodes, dropped)
    kept: list[tuple[ManagedPipelineTrigger, dict[str, Any] | None]] = []
    for trigger in triggers:
        config: dict[str, Any] | None = trigger.config
        if config:
            config = _scope_without(config, dropped, successors, sync_steps)
            if config is None:
                continue
        kept.append((trigger, config))
    return kept


def _sync_steps(nodes: list[ManagedPipelineNode], dropped: set[str]) -> dict[str, list[str]]:
    """The dropped steps that sync each connection, by connector id."""
    steps: defaultdict[str, list[str]] = defaultdict(list)
    for node in nodes:
        connector_id = str((node.config or {}).get("connector_id") or "").strip()
        if node.node_key in dropped and connector_id:
            steps[connector_id].append(node.node_key)
    return steps


def _scope_without(
    config: dict[str, Any],
    dropped: set[str],
    successors: dict[str, list[str]],
    sync_steps: dict[str, list[str]],
) -> dict[str, Any] | None:
    """A trigger's config with the dropped steps taken out of its scope, or None when
    nothing is left to run. The template's own config is never changed.

    The dispatcher reads three scopes (``trigger_helpers``):

    - ``target_node_keys`` runs exactly those steps. The dropped ones are removed.
    - ``start_node_keys`` runs those steps and everything after them. A dropped
      start is replaced by the first kept steps after it, so the copy still
      runs what the template ran once the sync had finished.
    - A schedule with neither but a ``connector_id`` label starts at that
      connection's sync steps. Those are dropped, so it becomes a start scope
      at the steps after them, and the label (another project's connector) goes.
    """
    kept = dict(config)
    targets = config.get("target_node_keys")
    if isinstance(targets, list) and targets:
        remaining = [str(key) for key in targets if str(key) not in dropped]
        if not remaining:
            return None
        kept["target_node_keys"] = remaining
        return kept
    starts = config.get("start_node_keys")
    connector_id = str(config.get("connector_id") or "").strip()
    if isinstance(starts, list) and starts:
        start_keys = [str(key) for key in starts]
    elif "start_node_keys" not in config and connector_id in sync_steps:
        start_keys = sync_steps[connector_id]
        kept.pop("connector_id")
    else:
        return kept
    remaining = _first_kept_steps(start_keys, dropped, successors)
    if not remaining:
        return None
    kept["start_node_keys"] = remaining
    return kept


def _first_kept_steps(
    keys: list[str], dropped: set[str], successors: dict[str, list[str]]
) -> list[str]:
    """``keys`` with each dropped step replaced, in its place, by the first kept steps after it."""
    found: list[str] = []
    seen: set[str] = set()
    pending = list(reversed(keys))
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        if key in dropped:
            pending.extend(reversed(successors.get(key, [])))
        else:
            found.append(key)
    return found
