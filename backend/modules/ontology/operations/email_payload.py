"""Resolution and validation of an email operation's payload.

Deliberately free of credentials, providers, and transport: this module turns
an operation type plus its run into the exact recipients, subject, and body a
send would use, and nothing else. The email adapter calls it and then delivers;
the approval preview calls it and then stops. That split is what makes the
preview safe -- an operator opening an approval card cannot reach a send path,
because the code that shows the payload has no way to transmit it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations.errors import OperationValidationError


@dataclass(frozen=True)
class EmailPayload:
    """A validated email payload: everything except who sends it and how.

    Plain values only -- the target draft is read to source them and is not
    carried here, so the delivery stamp a send writes onto that row stays
    visible in the function that writes it.
    """

    provider: str | None
    gmail_connector_id: uuid.UUID | None
    recipient_addresses: list[str]
    subject: str
    body_text: str | None
    body_html: str | None


def resolve_acting_user_id(run: OntologyOperationRun) -> uuid.UUID | None:
    """The user an outreach send is attributed to, for per-user sender identity.

    Prefer the approver (the human who took responsibility for the send), then
    the executor, then a human proposer. An agent-proposed run with no human in
    the loop resolves to ``None`` -- the tenant default sender then applies, so
    automated sends never silently borrow whichever user happened to touch the
    run.
    """
    if run.approved_by is not None:
        return run.approved_by
    if run.executed_by is not None:
        return run.executed_by
    if run.proposed_by is not None and (run.proposed_by_kind or "user") == "user":
        return run.proposed_by
    return None


def _draft_recipients(raw: Any) -> list[dict[str, str]]:
    """Normalize a draft's structured ``recipients`` list.

    Each entry must carry an email; a malformed list fails the run loudly (the
    operator fixes or removes the row) before anything sends. Address SHAPE is
    validated later, once, by ``normalize_recipients`` over the assembled
    ``to`` list.
    """
    if raw in (None, ""):
        return []
    if not isinstance(raw, list):
        raise OperationValidationError(
            "draft 'recipients' must be a list of {name, email, role} objects"
        )
    rows: list[dict[str, str]] = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise OperationValidationError(
                f"draft recipients[{index}] must be a {{name, email, role}} object"
            )
        email = str(entry.get("email") or "").strip()
        name = str(entry.get("name") or "").strip()
        role = str(entry.get("role") or "").strip()
        if not email:
            label = name or role or f"#{index + 1}"
            raise OperationValidationError(f"draft recipient {label!r} has no email address")
        rows.append({"name": name, "email": email, "role": role})
    return rows


def _address_list(raw: Any) -> list[str]:
    """Extract non-empty address strings from a ``recipient_addresses`` value.

    The campaign/outreach operations resolve every approved contact into a
    plain ``recipient_addresses`` JSON list of email strings -- the value the
    approval UI edits -- so it is a first-class ``To`` source alongside the
    structured ``recipients`` objects. A non-list value yields no addresses
    (the next precedence source is tried); blank entries are dropped. Address
    SHAPE is validated once, later, by ``normalize_recipients``.
    """
    if not isinstance(raw, list):
        return []
    return [text for text in (str(item or "").strip() for item in raw) if text]


def adapter_provider(operation_type: OntologyOperationTypeDefinition) -> str | None:
    """The provider an email operation is pinned to, or ``None`` for "whatever
    the acting user or tenant is configured with"."""
    config = operation_type.adapter_config or {}
    return str(config.get("provider") or "").strip().lower() or None


def source_subject_and_body(
    parameters: dict[str, Any],
    target_properties: dict[str, Any],
) -> tuple[Any, Any, Any]:
    """The raw ``(subject, body_text, body_html)`` an operation would send.

    Run parameters win over the target draft (``subject`` <- ``subject``,
    ``body_text`` <- ``body``; ``body_html`` has no target fallback), so a fully
    self-sourcing operation with no parameters still sends the draft it targets.
    Returned unvalidated so the approval preview can show an operator the draft
    behind a payload that does not yet validate.
    """
    subject = parameters.get("subject")
    if subject is None:
        subject = target_properties.get("subject")
    body_text = parameters.get("body_text")
    if body_text is None:
        body_text = target_properties.get("body")
    return subject, body_text, parameters.get("body_html")


def resolve_email_payload_from_properties(
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    target_properties: dict[str, Any],
) -> EmailPayload:
    """Resolve and validate the payload one email operation run would send.

    Recipients (the ``To`` list) are self-sourcing with this precedence: an
    explicit ``run.parameters['to']`` wins as an operator/transform override;
    else the resolved ``recipient_addresses`` list (a plain list of email
    strings the approval UI edits, so it is authoritative) from the run params
    then the target draft; else the target draft's structured ``recipients``
    JSON list supplies every address for a single multi-recipient send; else
    the single ``recipient_email`` property is the backward-compatible
    fallback. When none yields an address the run fails - never a silent no-op.
    ``subject``/``body_text``/``body_html`` are self-sourced the same way
    (``subject`` <- ``subject``, ``body_text`` <- ``body``; ``body_html`` has
    no target fallback), so a fully self-sourcing operation (no run parameters)
    still addresses a real send from the draft it targets. Every address is
    validated here, before any provider call.

    This is the pure form: it is handed the target's properties and never reads
    them. ``resolve_email_payload`` is the wrapper the SEND uses, which reads the
    real row -- the system sends with the operation's authority, not with the
    authority of whoever happened to open the approval screen. The approval PREVIEW
    calls this function directly with the caller's redacted view, so the addresses
    and draft it displays are ones that reader is entitled to see. Splitting it this
    way keeps the precedence in exactly one place without giving any send-capable
    entry point a parameter that substitutes the properties under it.
    """
    from backend.modules.communications.email_sender import (
        EMAIL_PROVIDERS,
        EmailDeliveryError,
        normalize_recipients,
    )

    config = (run.result or {}).get("config") or operation_type.adapter_config or {}
    provider = adapter_provider(operation_type)
    if provider is not None and provider not in EMAIL_PROVIDERS:
        raise OperationValidationError(
            f"email adapter provider must be one of {EMAIL_PROVIDERS}, got {provider!r}"
        )
    gmail_connector_id: uuid.UUID | None = None
    if provider == "gmail" and config.get("connector_id"):
        try:
            gmail_connector_id = uuid.UUID(str(config["connector_id"]))
        except ValueError as exc:
            raise OperationValidationError("email adapter connector_id must be a UUID") from exc
    parameters = run.parameters or {}
    recipients = _draft_recipients(target_properties.get("recipients"))
    override_to = parameters.get("to")
    param_addresses = _address_list(parameters.get("recipient_addresses"))
    draft_addresses = _address_list(target_properties.get("recipient_addresses"))
    # An explicitly-empty ``to`` (""/[]) is treated as "not overriding" so it
    # falls through to the next source rather than failing outright; a non-empty
    # (or non str/list) override is taken as-is.
    if override_to is not None and (not isinstance(override_to, (str, list)) or bool(override_to)):
        to: Any = override_to
    elif param_addresses:
        to = param_addresses
    elif recipients:
        to = [entry["email"] for entry in recipients]
    elif draft_addresses:
        to = draft_addresses
    else:
        single = parameters.get("recipient_email") or target_properties.get("recipient_email")
        to = single if single else None
    subject, body_text, body_html = source_subject_and_body(parameters, target_properties)
    if to is None or (isinstance(to, (str, list)) and not to):
        raise OperationValidationError(
            "email run payload requires a recipient ('to', a "
            "'recipient_addresses' list, a 'recipients' list, or a "
            "'recipient_email')"
        )
    if not isinstance(subject, str) or not subject.strip():
        raise OperationValidationError("email run payload requires a non-empty 'subject'")
    has_text = isinstance(body_text, str) and bool(body_text.strip())
    has_html = isinstance(body_html, str) and bool(body_html.strip())
    if not has_text and not has_html:
        raise OperationValidationError("email run payload requires 'body_text' or 'body_html'")
    try:
        recipient_addresses = normalize_recipients(to)
    except EmailDeliveryError as exc:
        raise OperationValidationError(str(exc)) from exc
    return EmailPayload(
        provider=provider,
        gmail_connector_id=gmail_connector_id,
        recipient_addresses=recipient_addresses,
        subject=subject,
        body_text=body_text if has_text else None,
        body_html=body_html if has_html else None,
    )


def resolve_email_payload(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
) -> EmailPayload:
    """The payload a live send would transmit, read as the transaction's principal.

    Protected values live outside the stored properties document; they are
    rejoined exactly when the principal the send runs as may read them, so a
    message never carries a value its sender could not read. A reader-scoped view
    for the preview goes through :func:`resolve_email_payload_from_properties`.
    """

    from backend.modules.ontology.record_rendering import render_entity

    target = session.get(Entity, run.target_entity_id)
    rendered = render_entity(session, target) if target is not None else None
    return resolve_email_payload_from_properties(
        operation_type=operation_type,
        run=run,
        target_properties=dict(rendered["properties"]) if rendered is not None else {},
    )


__all__ = [
    "EmailPayload",
    "adapter_provider",
    "resolve_acting_user_id",
    "resolve_email_payload",
    "resolve_email_payload_from_properties",
    "source_subject_and_body",
]
