"""Agent event types for SSE streaming.

Text streaming protocol:

- ``text_delta`` -- ``{"text": str}``. Incremental visible text emitted as
  the model streams, batched on sentence boundaries / a short interval.
  Deltas cover both inter-tool narration (a narration segment ends
  implicitly at the next ``tool_start``) and the final answer.
- ``text_final`` -- ``{"text": str, "replaces_stream": bool}``. The full
  validated turn text emitted after malformed-text repair, continuation
  nudges, and claim-citation validation resolve. Clients replace the text
  accumulated from deltas since the last tool event with this text;
  ``replaces_stream`` is true when the streamed deltas diverge from it
  (repair rewrote the text, or an empty final clears stale deltas). An empty
  final can also arrive mid-turn: the provider broke off and the step is asked again.

Persistence stores consolidated ``text`` entries (narration segments plus
the final text), never individual deltas.

Deliverable cascade events (emitted by the loop's continuation layer):

- ``deliverable_cascade`` -- ``{"filename", "continuation", "reasons"}`` when an
  idle turn is re-prompted with the live manifest and a push to keep
  drafting/verifying toward delivery, or ``{"filename", "suppressed":
  "steering"}`` when an operator message outranked the manifest for that turn.
  The cascade never gives up on a turn count — only a delivered file ends it.
- ``deliverable_plan_reduced`` -- ``{"filename", "previous_sections",
  "new_sections", "previous_target_pages", "new_target_pages"}`` when an
  armed plan is re-registered smaller — the visible-retreat signal.
"""

from dataclasses import dataclass, field

from backend.core.io.sse import format_sse


@dataclass
class AgentEvent:
    type: str
    data: dict = field(default_factory=dict)

    def to_sse(self) -> str:
        return format_sse(self.type, self.data)
