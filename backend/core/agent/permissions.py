"""Permission modes and per-call previews for agent tool execution.

Lodge's agent applied every write the moment the model asked for it. The
only consent rail was a ``confirm_redefine`` flag on one tool family,
which asked the *model* to confirm rather than the operator -- the model
satisfied it by resending the same payload with the flag set, so no
human was ever involved. It has since been deleted in favour of this
module. Anything else -- materializing entities, executing SQL,
rewriting an automation -- happened silently and was explained
afterwards, if at all.

This module is the general rail. Three pieces:

``PermissionMode``
    What the operator has authorised for this run. ``APPROVE`` is the
    default because silent mutation is the surprising behaviour, not the
    safe one.

``ToolPreview``
    What the tool is *about* to do, concretely. A preview reading
    "update automation" is a bug: the operator is being asked to approve
    something they cannot see. The preview carries the real subject and
    the real field values so the prompt shows the actual change.

``resolve``
    The single decision function the loop calls before ``execute``.

Enforcement lives in the registry rather than here: a tool that mutates
must override ``mutation_kind`` and ``preview`` or it cannot register.
That is deliberate. A permission system that a new tool can silently opt
out of is decoration, and the failure is invisible until it has already
written something.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

# Tools declaring this mutation kind are pure reads: never gated, never
# previewed, and exempt from the registry ratchet.
READ: str = "read"

# Writes that touch the agent's own run state rather than the operator's
# project: goals, the plan checklist, which workspace tab is open. These
# are real rows, but there is nothing an operator would approve or could
# meaningfully refuse -- prompting to open a tab or tick off a checklist
# item would train people to click through prompts without reading them,
# which is how a permission rail stops working.
#
# This category exists so those tools do not have to lie and call
# themselves read-only. Widening it is a security decision: if a tool
# changes entities, documents, tables, or automations, it is not SESSION.
SESSION: str = "session"

# Kinds that never raise a prompt, in any mode.
UNGATED: frozenset[str] = frozenset({READ, SESSION})

# The default a tool inherits when it has not classified itself. The
# registry rejects it for anything that is not read-only, so it should
# never reach ``resolve`` in practice; treated as a mutation if it does.
UNCLASSIFIED: str = "unclassified"


class PermissionMode(str, Enum):
    """What the operator has authorised for this run."""

    # Reads only. Writes are refused with an explanation the model can
    # act on, so a planning run cannot change anything by accident.
    PLAN = "plan"

    # Default. Every mutation stops and shows the operator what it is
    # about to do.
    APPROVE = "approve"

    # Historical behaviour: apply everything without asking. Still
    # supported for unattended and scheduled runs, where there is no
    # operator to prompt.
    AUTO = "auto"

    @classmethod
    def parse(cls, value: Any) -> "PermissionMode":
        """Coerce a stored or request-supplied value, defaulting to APPROVE.

        Defaults toward the cautious mode: an unrecognised or missing
        value must never silently widen what the agent may do.
        """
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            # Defensive compatibility for callers that serialized a regular
            # ``Enum`` with ``str(member)`` instead of ``member.value``.
            # Without this, "PermissionMode.AUTO" silently narrowed to
            # APPROVE and nested tools raised prompts inside an Auto run.
            normalized = normalized.removeprefix("permissionmode.")
            try:
                return cls(normalized)
            except ValueError:
                return cls.APPROVE
        return cls.APPROVE


class Outcome(str, Enum):
    """What the loop should do with a pending tool call."""

    ALLOW = "allow"
    PROMPT = "prompt"
    BLOCK = "block"


@dataclass(frozen=True)
class ToolPreview:
    """The concrete action a tool is about to take.

    ``summary`` is one line an operator can judge without expanding
    anything. ``details`` are the field-level specifics: the node keys,
    the SQL text, the entity counts, the target host. ``subject`` names
    the thing being changed and is what "approve for the rest of this
    run" remembers.
    """

    summary: str
    subject: str
    details: list[tuple[str, str]] = field(default_factory=list)
    reversible: bool = True

    def __post_init__(self) -> None:
        if not self.summary.strip():
            raise ValueError("ToolPreview.summary must be a non-empty description")
        if not self.subject.strip():
            raise ValueError("ToolPreview.subject must name what is being changed")

    def to_event(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "subject": self.subject,
            "details": [{"label": label, "value": value} for label, value in self.details],
            "reversible": self.reversible,
        }


@dataclass(frozen=True)
class Resolution:
    outcome: Outcome
    mutation_kind: str
    preview: ToolPreview | None = None
    reason: str | None = None


def resolve(
    *,
    mode: PermissionMode,
    mutation_kind: str,
    preview: ToolPreview | None,
    already_approved: bool = False,
) -> Resolution:
    """Decide whether a tool call runs, prompts, or is refused.

    ``already_approved`` carries a prior "approve for this run" answer for
    the same subject, so an operator who approved a host or an automation
    is not asked again on every subsequent call.
    """
    if mutation_kind in UNGATED:
        return Resolution(outcome=Outcome.ALLOW, mutation_kind=mutation_kind)

    if mode is PermissionMode.PLAN:
        return Resolution(
            outcome=Outcome.BLOCK,
            mutation_kind=mutation_kind,
            preview=preview,
            reason=(
                "This run is in plan mode, which allows reads only. "
                "Describe the change you would make and let the operator "
                "switch modes to apply it."
            ),
        )

    if mode is PermissionMode.AUTO or already_approved:
        return Resolution(outcome=Outcome.ALLOW, mutation_kind=mutation_kind, preview=preview)

    if preview is None:
        # A mutating tool with no preview cannot be shown to the operator,
        # and approving an invisible action is worse than refusing it. The
        # registry ratchet should make this unreachable.
        return Resolution(
            outcome=Outcome.BLOCK,
            mutation_kind=mutation_kind,
            reason=(
                "This tool mutates state but did not describe what it would "
                "do, so it cannot be approved."
            ),
        )

    return Resolution(outcome=Outcome.PROMPT, mutation_kind=mutation_kind, preview=preview)


class MutationNotRecorded(Exception):
    """An allowed change could not be recorded before it ran, so it was refused."""

    def __init__(self, tool_name: str) -> None:
        super().__init__(
            f"{tool_name} could not be recorded on the run before it ran, so it was not "
            "made. Nothing was changed."
        )


def record_allowed_mutation(
    recorder: Callable[[str, str], None] | None,
    *,
    tool_name: str,
    mutation_kind: str,
) -> None:
    """Hand an allowed, gated call to the run's write-ahead record, if any.

    Ungated kinds change nothing the operator owns, so they are not recorded.
    Raises :class:`MutationNotRecorded` when the record fails; the caller
    refuses the call.
    """
    if recorder is None or mutation_kind in UNGATED:
        return
    try:
        recorder(tool_name, mutation_kind)
    except Exception as exc:
        raise MutationNotRecorded(tool_name) from exc
