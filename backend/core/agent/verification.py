"""Independent verification of a durable goal's completion.

Replaces a substring blocklist. The previous gate matched the agent's
final prose against phrases like "not exhaustive" and "starter build",
which meant it could only catch a model that *confessed*. A run that
delivered five rows of a seventy-one row roster, from the wrong season,
and called itself "complete and verified" passed cleanly because it
happened to word its answer differently.

The shape here follows Codex's review task
(``codex-rs/core/src/tasks/review.rs``): completion is checked by a
separate agent, in a fresh context, that returns structured findings
rather than a boolean. Two properties matter and neither is negotiable:

*Independent context.* The verifier never sees the transcript that
produced the work. Inheriting that reasoning is how a model talks itself
into accepting its own output.

*Artifacts, not prose.* For materialized-deliverable goals, the verifier is
given what the run actually produced -- table names, row counts, column names,
asset ids -- and compares that against the objective. The final answer is
supplied only as a claim to be checked, never as evidence. Operational goals
whose governed state is not represented in that inventory remain indeterminate
rather than being falsely rejected for not producing a separate file.

Unlike Codex's ``ReviewOutputEvent`` there is no confidence float. A
number invites a threshold, a threshold invites tuning, and the decision
here is categorical: the objective is met or it is not.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import asdict, dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

COMPLETE = "complete"
INCOMPLETE = "incomplete"
INDETERMINATE = "indeterminate"

# Bounds the artifact inventory handed to the verifier. Far above a real
# run; a goal that produced more than this has other problems, and the
# count is reported so the verifier knows the list was cut.
_MAX_ARTIFACTS = 100

# Hard ceiling on the verification call. The agent client inherits a
# 600s provider timeout, which is right for a working turn and wrong
# here: verification runs after the work is already done, so a slow
# provider must not be able to hold a finished run open for ten minutes.
# Timing out fails open, exactly like any other verifier error.
_VERIFY_TIMEOUT_SECONDS = 90.0

_SYSTEM_PROMPT = """\
You verify whether an agent's stated objective was actually accomplished.

You are given the objective and an inventory of what the run produced.
You did not do the work and you have not seen the agent's reasoning.

Judge the artifacts against the objective. The agent's final answer is a
claim, not evidence: if it says "complete" but the artifacts do not
support that, the objective is not met.

The artifact inventory covers materialized deliverables such as files and
tables. It does not inventory governed ontology mutations, operation runs,
branch commits, approvals, or other durable workspace state. An empty inventory
therefore proves that no materialized deliverable was captured; it does not prove
that an operational workflow made no durable changes. If the objective does not
explicitly request a file, table, report, or other materialized deliverable, do
not reject completion merely because this inventory is empty. Use
"indeterminate" when the supplied evidence cannot settle an operational goal.

Look specifically for:
- Scope shortfalls: a table with far fewer rows than the objective implies.
- Wrong target: an artifact whose source or subject does not match what
  was asked for (wrong year, wrong entity, wrong dataset).
- Missing deliverable: the objective explicitly asked for a materialized file,
  table, report, or similar output and the inventory contains nothing matching it.
- Partial labelling: an artifact that names itself "partial", "sample",
  "representative", or similar.

Reply with JSON only:
{"verdict": "complete" | "incomplete" | "indeterminate",
 "explanation": "<one or two sentences>",
 "findings": [{"title": "<short>", "detail": "<specific, cites the artifact>"}]}

Use "indeterminate" only when the inventory genuinely cannot settle the
question. Findings must be concrete and reference the artifact; do not
speculate about work you cannot see."""


@dataclass(frozen=True)
class VerificationFinding:
    title: str
    detail: str


@dataclass(frozen=True)
class VerificationVerdict:
    verdict: str
    explanation: str
    findings: list[VerificationFinding] = field(default_factory=list)

    @property
    def accepts_completion(self) -> bool:
        """Whether the run may be recorded as complete.

        ``indeterminate`` accepts. A verifier that cannot tell must not
        be able to trap a finished goal in a loop it has no way to exit;
        the findings still surface to the operator.
        """
        return self.verdict != INCOMPLETE

    def to_event(self) -> dict[str, Any]:
        return asdict(self)


def describe_artifacts(artifacts: list[dict[str, Any]]) -> str:
    """Render the run's outputs as the verifier's evidence.

    Deliberately mechanical: every value here comes from the database,
    not from anything the agent wrote about its own work.
    """
    if not artifacts:
        return "(the run produced no durable artifacts)"
    shown = artifacts[:_MAX_ARTIFACTS]
    lines = [json.dumps(item, default=str, sort_keys=True) for item in shown]
    if len(artifacts) > len(shown):
        lines.append(f"... {len(artifacts) - len(shown)} more not shown")
    return "\n".join(lines)


def parse_verdict(raw: str) -> VerificationVerdict:
    """Parse the verifier's reply, failing toward accepting completion.

    A malformed verdict is a verifier bug, not evidence that the work is
    unfinished. Rejecting on a parse error would let a flaky verifier
    hold a finished goal open indefinitely, so this returns
    ``indeterminate`` and says so.
    """
    text = (raw or "").strip()
    if text.startswith("```"):
        # Models wrap JSON in fences despite being asked not to.
        text = text.strip("`")
        _, _, text = text.partition("\n")
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return VerificationVerdict(
            verdict=INDETERMINATE, explanation="Verifier returned no JSON object."
        )
    try:
        payload = json.loads(text[start : end + 1])
    except ValueError:
        return VerificationVerdict(
            verdict=INDETERMINATE, explanation="Verifier returned invalid JSON."
        )
    if not isinstance(payload, dict):
        return VerificationVerdict(
            verdict=INDETERMINATE, explanation="Verifier returned a non-object."
        )

    verdict = str(payload.get("verdict") or "").strip().lower()
    if verdict not in {COMPLETE, INCOMPLETE, INDETERMINATE}:
        verdict = INDETERMINATE
    findings = [
        VerificationFinding(
            title=str(item.get("title") or "").strip() or "(untitled)",
            detail=str(item.get("detail") or "").strip(),
        )
        for item in payload.get("findings") or []
        if isinstance(item, dict)
    ]
    return VerificationVerdict(
        verdict=verdict,
        explanation=str(payload.get("explanation") or "").strip(),
        findings=findings,
    )


def build_messages(
    *,
    objective: str,
    artifacts: list[dict[str, Any]],
    claim: str,
) -> list[dict[str, str]]:
    """The verifier's entire context. No transcript, by design."""
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"<objective>\n{objective.strip()}\n</objective>\n\n"
                f"<artifacts_produced>\n{describe_artifacts(artifacts)}\n"
                "</artifacts_produced>\n\n"
                "<agent_claim>\n"
                f"{claim.strip() or '(no final answer given)'}\n"
                "</agent_claim>"
            ),
        },
    ]


async def verify_completion(
    *,
    client: Any,
    model: str,
    objective: str,
    artifacts: list[dict[str, Any]],
    claim: str,
) -> VerificationVerdict:
    """Ask an independent agent whether the objective was met.

    A verifier that errors returns ``indeterminate`` rather than raising:
    the run has already done its work, and losing the completion to an
    infrastructure failure would be worse than accepting it with the
    failure recorded.
    """
    # An empty artifact inventory contains no evidence for this verifier to
    # judge. The prompt already says so, but provider models have still
    # converted "no captured file/table" into "the research result does not
    # exist" and trapped completed operational/research goals in a retry loop.
    # Registered materialized deliverables are enforced before this phase by
    # UpdateGoalTool's manifest audit. Everything else must fail open as
    # indeterminate rather than asking a model to infer absence from no data.
    if not artifacts:
        return VerificationVerdict(
            verdict=INDETERMINATE,
            explanation="No materialized artifacts were captured for independent review.",
        )

    try:
        response = await asyncio.wait_for(
            client.chat.completions.create(
                model=model,
                messages=build_messages(objective=objective, artifacts=artifacts, claim=claim),
            ),
            timeout=_VERIFY_TIMEOUT_SECONDS,
        )
        raw = response.choices[0].message.content or ""
    except asyncio.TimeoutError:
        logger.warning("Goal completion verifier timed out")
        return VerificationVerdict(verdict=INDETERMINATE, explanation="Verifier timed out.")
    except Exception:
        logger.exception("Goal completion verifier failed")
        return VerificationVerdict(verdict=INDETERMINATE, explanation="Verifier call failed.")
    return parse_verdict(raw)
