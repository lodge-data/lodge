"""Plain words for why a Run health entry needs attention.

Run health shows failures from every kind of background work: connection
syncs, pipelines, mappings, duplicate checks and Data Map loads. Each stores
the error its own code raised, and many of those were written for engineers:
internal error codes, HTTP client dumps with URLs, memory budgets, exception
class names. Shown as they are, they tell the person reading Run health
neither what happened nor what to do.

``plain_reason`` turns one stored error into a sentence that says what
happened and what to do next. The stored text is kept as ``detail`` so
nothing is lost: the panel shows it behind a details toggle. Messages Lodge
already writes plainly (a Slack channel the app cannot see, a skipped Asana
project) pass through unchanged, minus the internal prefix.

Translations match stable phrases raised by Lodge's own code. A contract test
checks every phrase below still exists in the code that raises it, so a
reworded error fails the test instead of silently losing its translation.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

from backend.core.connectors.sources.errors import redact_secrets
from backend.core.public_errors import INTERNAL, looks_raw, public_error_text

#: The prefix the connection sync worker puts on every stored failure.
_SYNC_PREFIX = re.compile(r"^Connector sync failed: [a-z_0-9]+ -- ")
#: The HTTP status some Lodge messages carry in front: ``403: Connection is ...``.
_STATUS_PREFIX = re.compile(r"^\d{3}: ")
#: An httpx status error: ``Client error '401 Unauthorized' for url '...'``,
#: usually followed by a "For more information check:" line.
_HTTPX_STATUS = re.compile(r"^(?:Client|Server) error '(?P<status>\d{3})[^']*' for url '[^']*'")
#: The generic API helper: ``API returned HTTP 404``.
_API_STATUS = re.compile(r"^API returned HTTP (?P<status>\d{3})\.?$")
#: A bare Python exception such as ``KeyError: 'channel'``, which names
#: nothing a person can act on.
_BARE_EXCEPTION = re.compile(r"^[A-Z][A-Za-z]*(?:Error|Exception)\b")


@dataclass(frozen=True)
class PlainReason:
    """What a person reads, and the stored error it came from."""

    text: str
    detail: str | None


@dataclass(frozen=True)
class _Known:
    """One error Lodge raises, matched by a phrase that stays stable."""

    phrase: str
    source: str
    pattern: re.Pattern[str]
    say: Callable[[re.Match[str]], str]


def _known(
    *,
    phrase: str,
    source: str,
    say: Callable[[re.Match[str]], str],
    pattern: str | None = None,
) -> _Known:
    return _Known(phrase, source, re.compile(pattern or re.escape(phrase)), say)


#: Errors raised in Lodge's own code, worded for the person who has to act.
#: ``source`` is the file that raises ``phrase``; the contract test reads it.
KNOWN_ERRORS: tuple[_Known, ...] = (
    _known(
        phrase="Ontology inputs changed during the pipeline; start a new run",
        source="backend/modules/managed_pipelines/ontology/readiness.py",
        say=lambda _: (
            "The Data Map's kinds or links changed while this run was going, so it stopped "
            "rather than load data under two different setups. Run it again."
        ),
    ),
    _known(
        phrase="Ontology policy changed during the pipeline; start a new run",
        source="backend/modules/managed_pipelines/ontology/readiness.py",
        say=lambda _: (
            "The project's access rules changed while this run was going, so it stopped "
            "rather than load data under two different rule sets. Run it again."
        ),
    ),
    _known(
        phrase="No active tabular ontology mapping or row-agent projection is configured",
        source="backend/modules/ontology/asset_contracts/not_set_up.py",
        say=lambda _: (
            "This table is not mapped into the Data Map, so this step had nothing to load. "
            "Map the table in the Data Map, or remove the step from the pipeline."
        ),
    ),
    _known(
        phrase="approved against an older table schema",
        source="backend/modules/ontology/asset_contracts/tabular.py",
        say=lambda _: (
            "The table's columns changed after its Data Map mapping was approved. Open the "
            "mapping, refresh it against the current columns, and approve it again."
        ),
    ),
    _known(
        phrase="exceeded bounded native capacity",
        source="backend/modules/ontology/tabular_mapping/materialization/native_selection.py",
        say=lambda _: (
            "This table was too large for Lodge to load in one pass, so the run stopped before "
            "it could run out of memory. Nothing was half-loaded. Run it again later. If it "
            "keeps stopping, contact Lodge support with the details below."
        ),
    ),
    _known(
        phrase="of safe native memory headroom",
        source="backend/modules/ontology/tabular_mapping/materialization/resource_budget.py",
        say=lambda _: (
            "Lodge's loading worker was short on memory, so it held this run instead of "
            "risking a partial load. Run it again."
        ),
    ),
    _known(
        phrase="Connection is not active. Reconnect before using it.",
        source="backend/core/connectors/security/accounts.py",
        say=lambda _: (
            "The account this step signs in with is disconnected. Reconnect it, then run "
            "this again."
        ),
    ),
    _known(
        phrase="component judge failed",
        source="backend/modules/ontology/identity_resolution/candidates/llm_judge_dispatch.py",
        pattern=r"component judge failed \(SpendLimitExceededError\)",
        say=lambda _: (
            "The AI review of possible duplicates reached this workspace's AI spending limit, "
            "so the run is on hold. Raise the limit or wait for it to reset, then run it again."
        ),
    ),
    _known(
        phrase="component judge failed",
        source="backend/modules/ontology/identity_resolution/candidates/llm_judge_dispatch.py",
        say=lambda _: (
            "The AI review of possible duplicates failed, so the run is on hold before it "
            "merges anything. Run it again. If it keeps failing, contact Lodge support with "
            "the details below."
        ),
    ),
    _known(
        phrase="operator cancelled the pipeline run",
        source="backend/modules/managed_pipelines/runs/finalization.py",
        say=lambda _: "Someone cancelled this run.",
    ),
    _known(
        phrase="business outcome assertions failed",
        source="backend/modules/managed_pipelines/runs/finalization.py",
        pattern=r"^(?P<failed>\d+) of (?P<total>\d+) business outcome assertions failed",
        say=lambda m: (
            f"{m['failed']} of {m['total']} checks in this pipeline's test scenario did not "
            "hold. Open the run to see which ones."
        ),
    ),
)


def _status_sentence(status: int, source: str) -> str:
    """What an HTTP status from a provider means for the person who set it up."""
    if status == 401:
        return (
            f"{source} rejected the saved sign-in or key. Reconnect the connection or enter "
            "a new key."
        )
    if status == 403:
        return (
            f"{source} refused access. The account this connection uses may have lost "
            "permission to what it reads. Restore the access in "
            f"{source}, or reconnect with an account that has it."
        )
    if status == 404:
        return (
            f"{source} could not find something this connection reads. It may have been "
            "deleted, moved, or unshared. Check the connection's settings."
        )
    if status == 429:
        return f"{source} is limiting how often Lodge can read it. Lodge will try again."
    if status >= 500:
        return f"{source} had a problem on its side. Lodge will try again."
    return f"{source} turned down Lodge's request (HTTP {status}). Check the connection's settings."


def _translate(message: str, source: str) -> str:
    for known in KNOWN_ERRORS:
        found = known.pattern.search(message)
        if found:
            return known.say(found)
    for status_error in (_HTTPX_STATUS, _API_STATUS):
        found = status_error.match(message)
        if found:
            return _status_sentence(int(found["status"]), source)
    if _BARE_EXCEPTION.match(message):
        return INTERNAL
    return public_error_text(message)


@lru_cache(maxsize=2048)
def plain_reason(raw: str | None, *, kind: str, label: str | None) -> PlainReason | None:
    """The sentence Run health shows for one stored error, and that error as detail.

    The detail is left out when it would only repeat the sentence, and when it
    carries internals: the API scrubs those, so the reader would see the
    sentence twice.
    """
    if raw is None or not raw.strip():
        return None
    stored = redact_secrets(raw.strip())
    message = _STATUS_PREFIX.sub("", _SYNC_PREFIX.sub("", stored, count=1).strip(), count=1)
    source = label if kind == "connection" and label else "The source"
    text = _translate(message, source)
    repeats = text in (stored, message)
    return PlainReason(text=text, detail=None if repeats or looks_raw(stored) else stored)


__all__ = ["KNOWN_ERRORS", "PlainReason", "plain_reason"]
