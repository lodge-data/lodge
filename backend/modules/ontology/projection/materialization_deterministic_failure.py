"""Hold automatic refresh of a mapping whose last run failed on its configuration.

A run that fails because the mapping (or the identity contract compiled from
it) is invalid fails identically on every retry: the source rows never enter
into it. Re-queuing it on each new source transaction, as the event path and the
freshness sweep do, put such a run back on the materialization job's single
slot every few minutes and delayed every other tenant's work.

The worker stamps the failed run with ``DETERMINISTIC_FAILURE_OPTION`` when the
exception that ended it belongs to a configuration class. Automatic enqueue then
holds until the mapping changes, with one re-probe per ``DETERMINISTIC_HOLD_REPROBE``
because a project-level cause (another mapping's contribution to the same
entity-type contract) can clear without this mapping changing. A manual
materialization is never held.

A run the database refuses because it changes records an enabled access rule
reads, without authority or an approved source, is the same kind of failure:
an automatic refresh carries no person, so every retry is refused until someone
with authority confirms the mapping as that rule's input. The refusal names the
rule, which the failed run records so the project's sheets waiting for
confirmation list it. Completing the approval lifts the hold in the same
transaction and marks the run released, so the next freshness sweep refreshes
the mapping without waiting out the failure backoff. The run error says what to
do instead of carrying the refused SQL statement.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.materialization_semantics import (
    MAPPING_CONTENT_FINGERPRINT_OPTION,
    mapping_content_fingerprint,
)

logger = logging.getLogger(__name__)

DETERMINISTIC_FAILURE_OPTION = "deterministic_failure"
INVALID_IDENTITY_CONTRACT = "invalid_identity_contract"
#: The run changed records an enabled access rule reads, without the authority
#: or approved source the database guard requires. Every automatic retry is
#: refused the same way until an administrator approves the mapping as an input.
UNAPPROVED_ACCESS_INPUT = "unapproved_access_input"
#: How ``lodge_private.guard_grant_input_statement`` refuses (SQLSTATE 42501).
ACCESS_INPUT_GUARD_REFUSAL = "Changing protected access inputs requires"
UNAPPROVED_ACCESS_INPUT_MESSAGE = (
    "This run changes records that an access rule uses to decide who sees what, "
    "and nobody with authority has approved that. Someone who manages access can "
    "confirm this sheet where the project lists sheets waiting for confirmation "
    "(project home or Access settings); the mapping then refreshes on its own."
)
#: Stamped on a run whose unapproved-input hold an approval released: the
#: failure is repaired, so the sweep retries it at once instead of backing off.
INPUT_APPROVED_OPTION = "input_approved_at"
#: How long a held mapping waits before one automatic run re-checks it.
DETERMINISTIC_HOLD_REPROBE = timedelta(hours=24)


def _deterministic_exceptions() -> tuple[tuple[type[BaseException], str], ...]:
    # Imported on use: the identity-resolution package imports back into the
    # projection package this module is loaded from.
    from backend.modules.ontology.identity_resolution.types_constants import (
        InvalidResolutionContractError,
    )

    return ((InvalidResolutionContractError, INVALID_IDENTITY_CONTRACT),)


def _is_access_input_refusal(exc: BaseException) -> bool:
    original = getattr(exc, "orig", exc)
    return getattr(original, "pgcode", None) == "42501" and str(original).startswith(
        ACCESS_INPUT_GUARD_REFUSAL
    )


def _causes(exc: BaseException) -> list[BaseException]:
    seen: set[int] = set()
    chain: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__
    return chain


def refused_access_rule(exc: BaseException) -> uuid.UUID | None:
    """The access rule a protected-input refusal names in its DETAIL, else ``None``."""

    for current in _causes(exc):
        if not _is_access_input_refusal(current):
            continue
        original = getattr(current, "orig", current)
        detail = getattr(getattr(original, "diag", None), "message_detail", None) or ""
        prefix = "access rule "
        if detail.startswith(prefix):
            try:
                return uuid.UUID(detail[len(prefix) :].strip())
            except ValueError:
                return None
        return None
    return None


def classify_deterministic_failure(exc: BaseException) -> str | None:
    """The configuration class of ``exc`` (or of its cause), else ``None``.

    Only exceptions that no amount of waiting or new source data can clear are
    listed. Capacity, interruption, timeout and cache-consistency failures are
    transient and stay out: they keep their retries.
    """

    classes = _deterministic_exceptions()
    for current in _causes(exc):
        for exception_type, kind in classes:
            if isinstance(current, exception_type):
                return kind
        if _is_access_input_refusal(current):
            return UNAPPROVED_ACCESS_INPUT
    return None


def deterministic_failure_message(exc: BaseException) -> str | None:
    """The run error to show for a refusal whose database text means nothing to a person."""

    if classify_deterministic_failure(exc) == UNAPPROVED_ACCESS_INPUT:
        return UNAPPROVED_ACCESS_INPUT_MESSAGE
    return None


def deterministic_failure_option(kind: str) -> dict[str, Any]:
    return {"kind": kind, "recorded_at": utcnow().isoformat()}


def deterministic_failure_hold(
    latest: TabularOntologyMaterializationRun | None,
    mapping: TabularOntologyMapping | None,
) -> str | None:
    """Why automatic refresh is held, or ``None`` when it may proceed."""

    if latest is None or mapping is None or latest.status != "failed":
        return None
    options: Mapping[str, Any] = latest.execution_options or {}
    marker = options.get(DETERMINISTIC_FAILURE_OPTION)
    if not isinstance(marker, dict) or not marker.get("kind"):
        return None
    if options.get(MAPPING_CONTENT_FINGERPRINT_OPTION) != mapping_content_fingerprint(mapping):
        return None
    if latest.schema_fingerprint != mapping.schema_fingerprint:
        return None
    failed_at = latest.completed_at or latest.updated_at
    if failed_at is not None:
        if failed_at.tzinfo is None:
            failed_at = failed_at.replace(tzinfo=timezone.utc)
        if failed_at + DETERMINISTIC_HOLD_REPROBE <= datetime.now(timezone.utc):
            return None
    return (
        f"Automatic materialization is held: the last run failed on the mapping's "
        f"configuration ({marker['kind']}: {latest.error}). Edit the mapping, or start "
        "a manual materialization once the cause is fixed."
    )


def record_refused_rule(session: Session, run_id: uuid.UUID, rule_id: uuid.UUID) -> None:
    """Name the access rule that refused a failed run on its hold marker.

    The project's list of sheets waiting for confirmation reads it: the run
    wrote nothing, so no held record names the sheet. A run whose marker an
    approval already released is left as it is.
    """

    session.execute(
        text(
            "UPDATE tabular_ontology_materialization_runs SET execution_options="
            "jsonb_set(execution_options,ARRAY[CAST(:option AS text),'rule_id'],"
            "to_jsonb(CAST(:rule AS text))) "
            "WHERE id=:run AND status='failed' "
            "AND execution_options->CAST(:option AS text)->>'kind'=:kind"
        ),
        {
            "run": run_id,
            "rule": str(rule_id),
            "option": DETERMINISTIC_FAILURE_OPTION,
            "kind": UNAPPROVED_ACCESS_INPUT,
        },
    )


def note_access_refusal(
    open_session: Callable[[], Session], *, run_id: uuid.UUID, rule_id: uuid.UUID | None
) -> None:
    """After a run is refused for unapproved input, name the rule that refused it.

    Runs once the failure is recorded, so the project's sheets waiting for
    confirmation list this mapping. Failing leaves the run held, and is logged.
    """

    if rule_id is None:
        return
    try:
        with open_session() as session:
            record_refused_rule(session, run_id, rule_id)
            session.commit()
    except Exception:
        logger.exception("materialization %s: could not record the refusing rule", run_id)


def release_unapproved_input_hold(session: Session, mapping_id: uuid.UUID) -> int:
    """Lift the hold an unapproved access input put on a mapping's automatic refresh.

    Called in the transaction that completes the mapping's input approval, so
    the next automatic refresh runs with that approval instead of waiting out
    ``DETERMINISTIC_HOLD_REPROBE``. The released run is stamped with
    ``INPUT_APPROVED_OPTION`` so the sweep's failure backoff does not delay it
    either. Returns how many failed runs were released.
    """

    result = session.execute(
        text(
            "UPDATE tabular_ontology_materialization_runs "
            "SET execution_options=(execution_options-CAST(:option AS text))"
            "||jsonb_build_object(CAST(:released AS text),now()) "
            "WHERE mapping_id=:mapping AND status='failed' "
            "AND execution_options->CAST(:option AS text)->>'kind'=:kind"
        ),
        {
            "mapping": mapping_id,
            "option": DETERMINISTIC_FAILURE_OPTION,
            "released": INPUT_APPROVED_OPTION,
            "kind": UNAPPROVED_ACCESS_INPUT,
        },
    )
    return int(getattr(result, "rowcount", 0) or 0)


def released_by_input_approval(run: TabularOntologyMaterializationRun | None) -> bool:
    """Whether an input approval released this failed run's hold: retry it now."""

    return run is not None and INPUT_APPROVED_OPTION in (run.execution_options or {})


__all__ = [
    "DETERMINISTIC_FAILURE_OPTION",
    "DETERMINISTIC_HOLD_REPROBE",
    "INVALID_IDENTITY_CONTRACT",
    "UNAPPROVED_ACCESS_INPUT",
    "UNAPPROVED_ACCESS_INPUT_MESSAGE",
    "classify_deterministic_failure",
    "deterministic_failure_message",
    "deterministic_failure_hold",
    "deterministic_failure_option",
    "note_access_refusal",
    "refused_access_rule",
    "release_unapproved_input_hold",
    "released_by_input_approval",
]
