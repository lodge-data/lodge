"""Deterministic tool-state progression for context evaluations."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from backend.core.agent.evals.context_cases import ContextEvalCase


@dataclass
class ScriptedToolState:
    """Return fixture results only when calls follow the required lifecycle."""

    case: ContextEvalCase
    progress: int = 0
    result_occurrences: Counter[str] = field(default_factory=Counter)
    invalid_transitions: list[str] = field(default_factory=list)

    def resolve(self, argument: str) -> dict[str, Any]:
        if self.case.call_prerequisites:
            return self._resolve_prerequisite_case(argument)
        expected = (
            self.case.expected_calls[self.progress]
            if self.progress < len(self.case.expected_calls)
            else None
        )
        if argument != expected:
            return self._invalid_transition(
                argument, f"expected {expected!r}, received {argument!r}"
            )

        occurrence = self.result_occurrences[argument] + 1
        result = self.case.tool_result(argument, occurrence)
        self.result_occurrences[argument] = occurrence
        self.progress += 1
        return result

    def _resolve_prerequisite_case(self, argument: str) -> dict[str, Any]:
        if argument not in self.case.expected_calls:
            return self._invalid_transition(argument, "command is not part of this workflow")
        if self.result_occurrences[argument]:
            return self._invalid_transition(argument, "completed command cannot be repeated")
        missing = [
            prerequisite
            for prerequisite in self.case.call_prerequisites.get(argument, ())
            if not self.result_occurrences[prerequisite]
        ]
        if missing:
            return self._invalid_transition(
                argument, f"missing prerequisites: {', '.join(missing)}"
            )
        result = self.case.tool_result(argument)
        self.result_occurrences[argument] = 1
        return result

    def _invalid_transition(self, argument: str, reason: str) -> dict[str, Any]:
        self.invalid_transitions.append(argument)
        return {
            "error": f"invalid eval state transition for {argument!r}: {reason}",
            "error_kind": "invalid_state_transition",
            "retryable": False,
        }
