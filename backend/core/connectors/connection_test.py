"""Test a saved connection once and explain the result in plain words.

Runs the source's own reachability check with the credentials just saved, so
the person who typed a key learns at once whether the provider accepts it. The
outcome is classified with the same taxonomy a failed sync uses, which is what
the Connections page shows as "Needs attention".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, NamedTuple, Protocol, runtime_checkable

from sqlmodel import Session, col, select

from backend.core.connectors.sources.errors import (
    MAX_ERROR_MESSAGE_LEN,
    SIGN_IN_FIXABLE_KIND_VALUES,
    ConnectorError,
    ConnectorErrorKind,
    redact_secrets,
    truncate_error_message,
)
from backend.core.connectors.sources.spec import ConfigSpec
from backend.models.connectors.configs import ConnectorConfig

_MIN_MASKED_SECRET_LEN = 4


@runtime_checkable
class ClassifiedConnectionCheck(Protocol):
    """A source whose probe classifies a refused request itself, instead of
    reducing it to the bare reason `check_connection` returns."""

    def connection_error(self) -> ConnectorError | None: ...


@dataclass(frozen=True)
class ConnectionTestOutcome:
    """What one connection test found. `message` is for the person; `detail`
    is the provider's own (redacted) wording for whoever audits it."""

    ok: bool
    kind: str | None = None
    message: str | None = None
    detail: str | None = None
    is_terminal: bool = False
    tested: bool = True


class SecretNoun(NamedTuple):
    """How the messages name what was rejected: "The password", "The credentials"."""

    text: str
    plural: bool


def in_sentence(title: str) -> str:
    """A field title as it reads mid-sentence, keeping a leading acronym ("API key")."""
    return title if title[:2].isupper() else title[:1].lower() + title[1:]


def field_title(schema: dict[str, Any], key: str) -> str:
    """The field's schema title as it reads mid-sentence, or its key."""
    prop = (schema.get("properties") or {}).get(key) or {}
    title = prop.get("title")
    return in_sentence(title) if isinstance(title, str) and title else key


def secret_noun(spec: ConfigSpec, config: dict[str, Any]) -> SecretNoun:
    """Name the secret `config`'s sign-in uses by its title in the spec."""
    keys = spec.required_credentials(config) or list(
        spec.credentials_schema.get("properties") or {}
    )
    if len(keys) == 1:
        return SecretNoun(f"The {field_title(spec.credentials_schema, keys[0])}", False)
    return SecretNoun("The credentials", True)


def _plain_message(
    kind: str, noun: SecretNoun, fallback: str = "The connection test failed."
) -> str:
    """A sentence a non-technical teammate can act on, per error kind."""
    was, they, are, them, does = (
        ("were", "they", "are", "them", "do") if noun.plural else ("was", "it", "is", "it", "does")
    )
    messages = {
        ConnectorErrorKind.AUTH_REVOKED.value: (
            f"{noun.text} {was} rejected. Check that {they} {are} correct and still active."
        ),
        ConnectorErrorKind.CREDENTIALS_CORRUPTED.value: (
            f"{noun.text} could not be read. Enter {them} again."
        ),
        ConnectorErrorKind.PERMISSION_DRIFT.value: (
            f"{noun.text} {was} accepted, but {they} {does} not have access to this data."
        ),
        ConnectorErrorKind.FOLDER_NOT_FOUND.value: (
            "The address was not found. Check the connection's URL."
        ),
        ConnectorErrorKind.CONFIG_INVALID.value: (
            "The service refused the request. Check the connection's address and sign-in settings."
        ),
        ConnectorErrorKind.RATE_LIMITED.value: (
            "The service is limiting requests right now. Try again in a few minutes."
        ),
        ConnectorErrorKind.UPSTREAM_5XX.value: (
            "The service is having problems right now. Try again later."
        ),
        ConnectorErrorKind.NETWORK.value: (
            "Lodge could not reach the service. Check the address and try again."
        ),
    }
    return messages.get(kind, fallback)


def _secret_values(credentials: dict[str, Any]) -> list[str]:
    return [value for value in credentials.values() if isinstance(value, str)]


def _mask(text: str, secrets: list[str]) -> str:
    for value in secrets:
        if len(value) >= _MIN_MASKED_SECRET_LEN:
            text = text.replace(value, "***")
    return redact_secrets(text)[:MAX_ERROR_MESSAGE_LEN]


def run_connection_test(
    source: Any,
    *,
    credentials: dict[str, Any],
    noun: SecretNoun,
) -> ConnectionTestOutcome:
    """Run `source`'s check once. Never raises: a check that crashes is a
    failed test, classified by the source the way a failed sync would be."""
    secrets = _secret_values(credentials)
    try:
        if isinstance(source, ClassifiedConnectionCheck):
            error = source.connection_error()
        else:
            ok, reason = source.check_connection()
            error = (
                None if ok else ConnectorError.from_kind(ConnectorErrorKind.UNKNOWN, message=reason)
            )
    except Exception as exc:
        error = source.categorize_error(exc)
    if error is None:
        return ConnectionTestOutcome(ok=True)
    return ConnectionTestOutcome(
        ok=False,
        kind=error.kind,
        message=_plain_message(error.kind, noun),
        detail=_mask(error.message, secrets) if error.message else None,
        is_terminal=error.is_terminal,
    )


def untested_outcome(
    message: str = "Saved. Lodge will test the connection once its other settings are complete.",
) -> ConnectionTestOutcome:
    """Nothing was tested: by default because the connection is still being set
    up and the saved credentials wait for its other settings."""
    return ConnectionTestOutcome(ok=False, tested=False, message=message)


def settings_problem_outcome(
    exc: BaseException, credentials: dict[str, Any]
) -> ConnectionTestOutcome:
    """The source refused the connection's other settings, so it cannot run
    with any credentials until they are fixed. Not terminal: the credentials
    were not the problem, and a config edit resumes it."""
    return ConnectionTestOutcome(
        ok=False,
        kind=ConnectorErrorKind.CONFIG_INVALID.value,
        message="Saved, but the connection's other settings need fixing before it can work.",
        detail=_mask(truncate_error_message(exc), _secret_values(credentials)),
    )


def timed_out_outcome() -> ConnectionTestOutcome:
    """The test did not answer in time; transient, so the status is left alone."""
    return ConnectionTestOutcome(
        ok=False,
        kind=ConnectorErrorKind.NETWORK.value,
        message="The service did not answer in time. Try the test again.",
    )


def plain_error_message(kind: str | None, noun: SecretNoun) -> str | None:
    """The plain sentence for a stored `last_error_kind`, or None when there is none."""
    if not kind:
        return None
    return _plain_message(kind, noun, fallback="The last sync failed.")


def resume_connector(session: Session, connector: ConnectorConfig) -> None:
    """Return a connector blocked by an error to service.

    Used when the person fixes what broke it: a config edit or credentials
    that pass the connection test. Pipelines that use it start again on their
    own triggers; a connection has no schedule of its own to wake.
    """
    connector.status = "active"
    connector.last_error_kind = None
    connector.consecutive_failures = 0
    session.add(connector)


def resume_login_connections(session: Session, account_id: Any) -> list[str]:
    """Restart the login's connections a fresh sign-in repairs, and return their ids.

    Only connections stopped because the provider refused the login or the
    login lost sight of what they read come back. One stopped for its config
    or schema keeps its error until that is fixed.
    """
    stopped = session.exec(
        select(ConnectorConfig).where(
            ConnectorConfig.account_id == account_id,
            ConnectorConfig.status == "error",
            col(ConnectorConfig.last_error_kind).in_(SIGN_IN_FIXABLE_KIND_VALUES),
        )
    ).all()
    for connector in stopped:
        resume_connector(session, connector)
    return [str(connector.id) for connector in stopped]


def record_connection_test(
    session: Session, connector: ConnectorConfig, outcome: ConnectionTestOutcome
) -> None:
    """Make the connection's status say what the test found.

    A pass clears the error and resumes an errored connection. A failure is
    stored as the connection's last problem; one that retrying cannot fix
    (a rejected key) also stops the connection, the same way a failed sync
    would. Connections still being set up or disconnected keep their status,
    and so does every connection when nothing could be tested.
    """
    if not outcome.tested:
        return
    if outcome.ok:
        if connector.status == "error":
            resume_connector(session, connector)
        connector.last_error_kind = None
        connector.last_error_at = None
        connector.consecutive_failures = 0
    else:
        connector.last_error_kind = outcome.kind
        connector.last_error_at = datetime.now(timezone.utc)
        if outcome.is_terminal and connector.status == "active":
            connector.status = "error"
    session.add(connector)
