"""Bounding for the tool-result payload that reaches the model.

The operator's copy of a tool result has been bounded honestly for a while
(see ``ui_payload.bound_ui_tool_result``): it caps collections structurally,
records ``{shown, total}`` per path, and stamps ``_ui_bounded`` so the client
renders "showing 200 of 250,000". The model's copy was not. It went through a
single lexical cut::

    history_content[:max_result_chars] + f"[Truncated: {n} total chars]"

That is three separate failures in an agent-first product:

1. **The model receives invalid JSON.** The cut lands mid-token, so the agent
   cannot parse its own tool result and falls back to eyeballing a broken
   string.
2. **The marker says how much was lost, never what.** No collection, no count,
   no identity.
3. **There is no way to ask for the rest.** No offset, no cursor, no handle.

An agent that hits this reports "I can't safely identify the remaining items"
and stops, which is exactly what it should do -- the data really is
unreachable. The bug is that we made it unreachable.

Codex solves the same problem in three layers, and this module ports them:

* **Policy is a threaded parameter, in tokens** (``TruncationPolicy``), not a
  module constant, because different tool classes deserve different budgets
  and tokens are the scarce resource.
* **Head and tail are kept, with the true total stated up front.** For text
  that is ``truncate_middle`` plus a ``Total output lines:`` header. The end of
  an output is where errors and summaries live; keeping only the head throws
  away the part that usually matters most.
* **Nothing is ever left unreachable.** Over-budget output gets a recovery
  handle back to the full copy.

The one place this deliberately diverges from codex: codex only ever truncates
*text* (shell output, file contents, hook output), where a middle cut is
degraded but still readable. Lodge tool results are mostly structured JSON,
where a lexical cut produces something the model cannot parse at all. So the
structured path caps *collections* and preserves the envelope, which is the
same invariant expressed for a different shape: the output stays in its own
format and states its true size.

Codex's recovery handle is a filesystem path, because a shell command's output
exists nowhere else. Lodge's data is already durable in Postgres, so the
better handle is the tool itself re-called with an offset --
``retrieve_with: {tool, input}``. It survives the process and needs no
retention policy. Blob spill remains the backstop for payloads that no tool
can page.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from backend.core.agent.loop.ui_payload import STRUCTURAL_LIST_KEYS, serialized_bytes

# Matches ``compact.estimate_tokens`` and codex's ``approx_token_count``.
# Deliberately the same crude ratio rather than a real tokenizer: this runs on
# every tool call, and a bound that is 20% off costs nothing while a tokenizer
# import on the hot path costs milliseconds per call.
APPROX_BYTES_PER_TOKEN = 4


@dataclass(frozen=True)
class TruncationPolicy:
    """How much of one tool result the model is allowed to see.

    Denominated in tokens rather than characters because tokens are what the
    context window and the bill are measured in. ``byte_budget`` is the
    working currency, since every bound here measures serialized payloads.
    """

    tokens: int

    def byte_budget(self) -> int:
        return max(self.tokens, 0) * APPROX_BYTES_PER_TOKEN

    def with_reserved(self, reserved_bytes: int) -> TruncationPolicy:
        """Shrink by an already-committed cost.

        Callers attach a recovery handle or a header to a bounded payload, and
        that attachment must be paid for *before* truncating -- otherwise
        adding the handle pushes the result back over budget, which is the
        bug the handle exists to prevent. Codex budgets its spill footer the
        same way in ``spilled_hook_output_preview``.
        """

        return TruncationPolicy(
            tokens=max(self.tokens - approx_tokens_from_bytes(reserved_bytes), 0)
        )


def approx_token_count(text: str) -> int:
    return (len(text) + APPROX_BYTES_PER_TOKEN - 1) // APPROX_BYTES_PER_TOKEN


def approx_tokens_from_bytes(byte_count: int) -> int:
    if byte_count <= 0:
        return 0
    return (byte_count + APPROX_BYTES_PER_TOKEN - 1) // APPROX_BYTES_PER_TOKEN


def truncate_middle(text: str, policy: TruncationPolicy) -> str:
    """Keep the head and the tail, mark the removed middle.

    A port of codex's ``truncate_middle_chars``. Keeping only the head, which
    is what Lodge did, discards the end of the output -- where a stack trace's
    actual exception, a command's exit status, and a summary line all live.
    """

    budget = policy.byte_budget()
    total_chars = len(text)
    if budget <= 0:
        return _truncation_marker(total_chars)
    if total_chars <= budget:
        return text

    marker_allowance = len(_truncation_marker(total_chars))
    usable = max(budget - marker_allowance, 0)
    if usable <= 0:
        return _truncation_marker(total_chars)

    head_budget = usable // 2
    tail_budget = usable - head_budget
    head = text[:head_budget]
    tail = text[total_chars - tail_budget :] if tail_budget else ""
    return f"{head}{_truncation_marker(total_chars - head_budget - tail_budget)}{tail}"


def _truncation_marker(removed_chars: int) -> str:
    return f"\n…{removed_chars} chars truncated…\n"


def formatted_truncate_text(text: str, policy: TruncationPolicy) -> str:
    """``truncate_middle`` with the true size stated before the content.

    Port of codex's ``formatted_truncate_text``. Stating the total up front is
    what lets a model reason about whether it has enough, instead of
    discovering the shortfall after it has already drawn a conclusion.
    """

    if len(text) <= policy.byte_budget():
        return text
    total_lines = text.count("\n") + 1
    return f"Total output lines: {total_lines}\n\n{truncate_middle(text, policy)}"


@dataclass(frozen=True)
class PageSpec:
    """How a caller asks one tool for more of one collection.

    Declared by the tool (``Tool.paged_collections``) so the bounding
    chokepoint can turn "I dropped 42 of your 50 items" into "call me again
    like this". Without the declaration the chokepoint can still cap safely,
    but it has to tell the model the remainder is unreachable, which is a
    defect report rather than an affordance.
    """

    #: Result key holding the collection, e.g. ``"changes"`` or
    #: ``"documents"``. Nested paths are dotted: ``"checks.conflicts"``.
    path: str
    #: Tool input parameter that skips items.
    offset_param: str = "offset"
    #: Tool input parameter that bounds the page, when the tool has one.
    limit_param: str | None = "limit"
    #: Extra input that must be echoed back for the next page to mean the
    #: same thing -- filters, a search term, a selected commit. Without this
    #: the model pages a different collection than the one it was reading.
    carry_params: tuple[str, ...] = ()
    #: Where this tool publishes its own ``page_envelope`` for the
    #: collection, if it builds one. A tool that sizes its own page and a
    #: bound that shortens it further would otherwise disagree: the envelope
    #: would claim ``returned: 10`` beside six actual entries, and the agent
    #: would page from the wrong offset and skip four items silently. Naming
    #: the envelope lets the bound keep the two in step.
    envelope_path: str | None = None


def page_envelope(*, total: int, offset: int, returned: int) -> dict[str, Any]:
    """The one spelling of a page, for every agent-facing collection.

    Lodge had grown three incompatible spellings of this idea --
    ``{total, showing, offset}``, ``{matched, offset, returned, next_offset}``,
    and ``{shown, total}`` -- which is why the bounding layer could not reason
    about any of them and every new tool reinvented or forgot it.

    ``total`` is always the size of the whole matching collection, never the
    page length. A tool that reports the page length here teaches the agent
    that a 148-document corpus has 50 documents, and it will conclude the
    other 98 do not exist.
    """

    returned = max(returned, 0)
    offset = max(offset, 0)
    envelope = {"total": max(total, 0), "offset": offset, "returned": returned}
    if offset + returned < max(total, 0):
        envelope["next_offset"] = offset + returned
    return envelope


def _collection_paths(
    value: Any,
    *,
    path: str,
    depth: int,
    max_depth: int,
    found: list[tuple[str, list[Any]]],
) -> None:
    """Collect list-valued paths worth capping, largest-first later."""

    if depth > max_depth:
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _collection_paths(
                item,
                path=f"{path}.{key}" if path else str(key),
                depth=depth + 1,
                max_depth=max_depth,
                found=found,
            )
        return
    if isinstance(value, list):
        # Some lists are the payload's structure, not its rows: capping
        # ``columns`` changes what the remaining rows mean rather than how
        # many of them there are. ui_payload already refused to cap these;
        # the model's copy has to refuse for the same reason.
        if path.rsplit(".", 1)[-1] not in STRUCTURAL_LIST_KEYS:
            found.append((path, value))


def _set_at_path(payload: dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    cursor: Any = payload
    for part in parts[:-1]:
        cursor = cursor[part]
    cursor[parts[-1]] = value


def _fit_items(items: list[Any], budget_bytes: int) -> int:
    """Largest prefix length whose serialization fits ``budget_bytes``.

    Proportional guess then linear correction. Items in one collection are
    near-uniform in size, so the guess is usually right and the correction
    runs a handful of times, not once per item.
    """

    if budget_bytes <= 0 or not items:
        return 0
    full = serialized_bytes(items)
    if full <= budget_bytes:
        return len(items)
    guess = max(int(len(items) * budget_bytes / full), 0)
    guess = min(guess, len(items))
    while guess > 0 and serialized_bytes(items[:guess]) > budget_bytes:
        guess -= 1
    while guess < len(items) and serialized_bytes(items[: guess + 1]) <= budget_bytes:
        guess += 1
    return guess


def _allocate(sizes: list[int], available: int) -> list[int]:
    """Split ``available`` bytes across collections without starving any.

    Smallest first takes ``min(its size, an equal share of what is left)``, so
    a collection that needs less than its share releases the surplus to the
    larger ones. Capping the single biggest collection first instead would let
    one 10,000-row table consume the whole budget and evict a 3-item conflict
    list that was the actual answer.
    """

    order = sorted(range(len(sizes)), key=lambda index: sizes[index])
    allocation = [0] * len(sizes)
    remaining = available
    for position, index in enumerate(order):
        left = len(order) - position
        share = remaining // left if left else 0
        granted = min(sizes[index], max(share, 0))
        allocation[index] = granted
        remaining -= granted
    return allocation


def _retrieve_with(
    spec: PageSpec | None,
    *,
    tool_name: str,
    tool_input: dict[str, Any],
    next_offset: int,
    kept: int,
) -> dict[str, Any] | None:
    """The exact call that returns the next page, or None if there isn't one."""

    if spec is None:
        return None
    call_input: dict[str, Any] = {spec.offset_param: next_offset}
    if spec.limit_param and kept > 0:
        call_input[spec.limit_param] = kept
    for param in spec.carry_params:
        if param in tool_input:
            call_input[param] = tool_input[param]
    return {"tool": tool_name, "input": call_input}


def bound_model_tool_result(
    parsed_result: Any,
    result_str: str,
    *,
    policy: TruncationPolicy,
    tool_name: str,
    tool_input: dict[str, Any] | None = None,
    paged: dict[str, PageSpec] | None = None,
    max_depth: int = 4,
) -> tuple[str, dict[str, Any]]:
    """Bound one tool result for the model, never leaving it unreachable.

    Returns ``(history_content, report)``. The report names every collection
    that was capped and whether a recovery handle exists, so the caller can
    log a defect for any tool that dropped data it cannot page.

    Structured results are capped *structurally* and re-serialized, so what
    the model receives is always parseable JSON carrying its own true totals.
    Text results fall back to head-and-tail with the line count up front.
    """

    budget = policy.byte_budget()
    if len(result_str) <= budget:
        return result_str, {}
    if not isinstance(parsed_result, dict):
        return formatted_truncate_text(result_str, policy), {
            "shape": "text",
            "total_chars": len(result_str),
            "recoverable": False,
        }

    tool_input = tool_input or {}
    paged = paged or {}
    collections: list[tuple[str, list[Any]]] = []
    _collection_paths(
        parsed_result, path="", depth=0, max_depth=max_depth, found=collections
    )
    collections = [(path, items) for path, items in collections if items]
    if not collections:
        # Nothing structural to shed: the payload is one big scalar or deeply
        # nested past max_depth. Text bounding is the honest fallback.
        return formatted_truncate_text(result_str, policy), {
            "shape": "opaque",
            "total_chars": len(result_str),
            "recoverable": False,
        }

    skeleton = json.loads(json.dumps(parsed_result, default=str))
    for path, _items in collections:
        _set_at_path(skeleton, path, [])
    sizes = [serialized_bytes(items) for _path, items in collections]

    # The report and its note cost bytes, and they have to be paid for before
    # capping or attaching them pushes the payload back over budget -- the
    # exact failure the report exists to prevent. Their cost depends on what
    # survives (a ``retrieve_with`` handle is far larger than a bare count),
    # so rather than reserve a guessed constant, build the payload, measure
    # what the envelope actually cost, and re-fit against the truth. Two
    # passes converge because the second pass only shrinks item counts, which
    # cannot grow the envelope.
    overhead = serialized_bytes(skeleton)
    bounded: dict[str, Any] = {}
    report: dict[str, Any] = {}
    for _attempt in range(_MAX_FIT_PASSES):
        allocation = _allocate(sizes, max(budget - overhead, 0))
        bounded = json.loads(json.dumps(parsed_result, default=str))
        report = {}
        for (path, items), granted in zip(collections, allocation, strict=True):
            kept = _fit_items(items, granted)
            if kept >= len(items):
                continue
            _set_at_path(bounded, path, items[:kept])
            spec = paged.get(path)
            start = int(tool_input.get(spec.offset_param, 0) or 0) if spec else 0
            handle = _retrieve_with(
                spec,
                tool_name=tool_name,
                tool_input=tool_input,
                next_offset=start + kept,
                kept=kept,
            )
            report[path] = {
                "shown": kept,
                "total": len(items),
                **({"retrieve_with": handle} if handle else {"recoverable": False}),
            }
            _resync_envelope(bounded, spec, returned=kept, start=start)
        if not report:
            break
        bounded["truncated"] = True
        bounded["_truncated"] = report
        bounded["_truncation_note"] = _truncation_note(report)
        content = json.dumps(bounded, default=str)
        if len(content) <= budget:
            return content, {"shape": "structured", "collections": report}
        # Charge the measured envelope cost and try again.
        measured = len(content) - sum(
            serialized_bytes(_at_path(bounded, path)) for path, _items in collections
        )
        if measured <= overhead:
            break
        overhead = measured

    if not report:
        return formatted_truncate_text(result_str, policy), {
            "shape": "opaque",
            "total_chars": len(result_str),
            "recoverable": False,
        }
    # Capping was not enough (a giant scalar alongside the collections).
    # Text bounding is the last resort and is reported as unrecoverable.
    return formatted_truncate_text(json.dumps(bounded, default=str), policy), {
        "shape": "overflow",
        "total_chars": len(result_str),
        "recoverable": False,
        "collections": report,
    }


#: Build/measure/re-fit rounds before giving up on the structured shape.
_MAX_FIT_PASSES = 3


def _at_path(payload: dict[str, Any], path: str) -> Any:
    cursor: Any = payload
    for part in path.split("."):
        cursor = cursor[part]
    return cursor


def _resync_envelope(
    payload: dict[str, Any],
    spec: PageSpec | None,
    *,
    returned: int,
    start: int,
) -> None:
    """Point a tool's own page envelope at what actually survived the bound.

    A tool that sized its own page published ``returned``/``next_offset`` for
    the page it built. If the bound then shortens that page, those fields
    describe a page that no longer exists, and an agent paging from the stale
    ``next_offset`` skips exactly the items that were dropped -- silent data
    loss wearing the costume of correct pagination.
    """

    if spec is None or not spec.envelope_path:
        return
    try:
        envelope = _at_path(payload, spec.envelope_path)
    except (KeyError, TypeError):
        return
    if not isinstance(envelope, dict):
        return
    total = envelope.get("total")
    if not isinstance(total, int):
        return
    envelope["returned"] = returned
    if start + returned < total:
        envelope["next_offset"] = start + returned
    else:
        envelope.pop("next_offset", None)


def _truncation_note(report: dict[str, Any]) -> str:
    recoverable = [path for path, entry in report.items() if "retrieve_with" in entry]
    stranded = [path for path, entry in report.items() if "retrieve_with" not in entry]
    parts = []
    if recoverable:
        parts.append(
            "This result was shortened to fit. The totals in `_truncated` are the "
            "real sizes; page the rest with the `retrieve_with` call given for "
            f"{', '.join(sorted(recoverable))} before concluding anything about "
            "what these collections do or do not contain."
        )
    if stranded:
        parts.append(
            f"{', '.join(sorted(stranded))} was shortened and this tool cannot page it; "
            "narrow the request with filters instead of treating what you see as complete."
        )
    return " ".join(parts)
