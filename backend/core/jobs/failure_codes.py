"""Machine-readable codes stored next to a background failure's message.

A pipeline step, an agent task, a connector sync or an ingestion job fails
after the request that started it has returned. Its failure record is then the
only place the frontend learns what the user can do about it. The message stays
human text, and ``error_code`` names the condition. The frontend maps a code to
the page that fixes it, so records never store a link.

Only causes the user can fix get a code: AI the workspace has not connected
(``ai_not_configured``), which the HTTP routes answer with a 409 carrying the
same code, and a Free workspace that used this month's AI with no key of its
own (``free_ai_limit_reached``), lifted by connecting a key or upgrading.
"""

from __future__ import annotations

from typing import Optional

ERROR_CODE_KEY = "error_code"


def _known_codes() -> frozenset[str]:
    from backend.core.ops.spend_gate import FREE_AI_LIMIT_CODE
    from backend.modules.metering.customer_ai import AI_NOT_CONFIGURED

    return frozenset({AI_NOT_CONFIGURED, FREE_AI_LIMIT_CODE})


def known_failure_code(value: object) -> Optional[str]:
    """``value`` when it is a code this module defines, else ``None``.

    Read models pass stored values through this, so a record written by an
    older build or by hand cannot surface an unknown code.
    """
    return value if isinstance(value, str) and value in _known_codes() else None


def failure_code(exc: Optional[BaseException]) -> Optional[str]:
    """The fixable-failure code ``exc`` carries, else ``None``.

    Reads ``AINotConfiguredError.code`` or an ``error_code`` attribute set by
    a wrapper, and follows explicit ``raise ... from`` causes, so
    ``ManagedPipelineConflictError(str(exc)) from exc`` keeps the code. It does
    not follow implicit ``__context__``: an error raised while handling a
    refusal is a different failure.
    """
    from backend.modules.metering.customer_ai import AINotConfiguredError

    seen: set[int] = set()
    current = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, AINotConfiguredError):
            return current.code
        code = known_failure_code(getattr(current, ERROR_CODE_KEY, None))
        if code is not None:
            return code
        seen.add(id(current))
        current = current.__cause__
    return None
