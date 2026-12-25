"""Read-only resolution of what an email send operation would deliver.

Extracted from ``operations.py`` to keep that module under the hand-authored
size limit. Behavior is unchanged: the route is still declared and authorized
in ``operations.py``; only the resolution work moved here.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException

from backend.core.auth.base import AuthUser
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations.protected_values import withheld_record_ids
from backend.modules.ontology.operations.run_scope import in_recorded_scope
from backend.modules.ontology.record_rendering import render_entity

# Shown instead of a validation error when the draft uses values this reader may
# not read. The resolution this reader can run sees the draft without them, so
# its verdict is not the send's; the real message could quote a withheld value.
UNVERIFIABLE_ERROR = (
    "this draft cannot be checked here because it uses values you are not "
    "authorized to read"
)


def resolve_email_sender(
    session,
    *,
    tenant_id,
    acting_user_id: uuid.UUID | None,
    provider: str | None,
    adapter_config: dict,
) -> str | None:
    """The From address a live send would use, resolved without transmitting.

    Delegates to the same route resolution the send itself dispatches on, so a
    mailbox configured under Profile -> Email sending previews as the personal
    sender it will actually send from, not as an unconfigured tenant default.
    """
    from backend.modules.communications.user_email_identity import resolve_email_route

    cfg_from = str((adapter_config or {}).get("from_address") or "").strip() or None
    if provider == "gmail":
        # Gmail OAuth sends AS the connected account; the address is the
        # connector's, resolved at send time and not knowable from config.
        return cfg_from
    try:
        route = resolve_email_route(
            session,
            user_id=acting_user_id,
            tenant_id=tenant_id,
            requested_provider=provider,
            from_address=cfg_from,
        )
    except Exception:  # noqa: BLE001 - preview must never raise on config gaps
        return cfg_from
    if route.kind == "tenant_smtp":
        # The route settles that this send leaves from the tenant mailbox rather
        # than a personal one; the address itself is only ever read for display.
        from backend.modules.communications.smtp_sender import resolve_tenant_smtp_sender

        sender = resolve_tenant_smtp_sender(session, tenant_id)
        return sender.from_address if sender is not None else cfg_from
    return route.from_address or cfg_from


def _preview_properties(session, target: Entity | None) -> tuple[dict[str, Any], bool]:
    """The target's properties as THIS caller may see them, and whether any were withheld.

    An email operation is SELF-SOURCING: the subject, the body and the recipient
    addresses are properties of the target entity (``subject``, ``body``,
    ``recipients``, ``recipient_addresses``, ``recipient_email``), and this route is
    gated on read grade. The target is read on the caller's governed session, so
    a protected value appears only when the caller is cleared for it. ``withheld``
    says the target holds a protected value the caller may not read: everything
    displayed is then resolved over the caller's view, and any validation error is
    replaced with one that quotes nothing.

    The send path reads as the run's own principal; the preview is a read, by a
    person.
    """
    if target is None:
        return {}, True
    rendered = render_entity(session, target)
    if rendered is None:
        return {}, True
    withheld = bool(withheld_record_ids(session, AssetKind.ENTITY, [target.id]))
    return rendered.get("properties") or {}, withheld


def build_email_preview(
    session,
    *,
    run: OntologyOperationRun,
    user: AuthUser,
    parse_actor,
) -> dict | None:
    """Resolve the preview payload for an email send operation run, or None
    when the run's operation does not send email (there is nothing to preview).

    ``parse_actor`` is injected rather than imported so this module does not
    reach back into the API dependency layer.
    """
    from backend.modules.ontology.operations.email_payload import (
        EmailPayload,
        adapter_provider,
        resolve_acting_user_id,
        resolve_email_payload,
        resolve_email_payload_from_properties,
        source_subject_and_body,
    )
    from backend.modules.ontology.operations.errors import OperationValidationError

    def _resolve_preview() -> tuple[Any, str | None, list[str], Any, Any] | None:
        # Every read here resolves branch-scoped rows -- the operation
        # type and, crucially, the target entity whose properties source
        # the recipients and body. Reading them in the caller's checkout
        # rather than the run's would show a reviewer on Main the draft
        # built from Main's copy of the entity, and they would approve a
        # branch run on the strength of it.
        op = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
        if op is None or op.execution_adapter != "email":
            return None
        # Resolved from the target as this reader's governed session sees it. When
        # nothing is withheld that is the stored row, and whether the send will
        # work is a fact about the operation. Only the error survives from this
        # resolution.
        recipient_error: str | None = None
        real: EmailPayload | None = None
        try:
            real = resolve_email_payload(session, operation_type=op, run=run)
        except OperationValidationError as exc:
            recipient_error = str(exc)

        visible_properties, withheld = _preview_properties(
            session, session.get(Entity, run.target_entity_id)
        )
        if not withheld:
            # Nothing was redacted, so the caller's view IS the real row and a
            # second resolution would re-decide every precedence and re-validate
            # every address for the same answer.
            if real is not None:
                return (
                    op,
                    recipient_error,
                    real.recipient_addresses,
                    real.subject,
                    real.body_text or real.body_html,
                )
            subject, body_text, body_html = source_subject_and_body(
                run.parameters or {}, visible_properties
            )
            return op, recipient_error, [], subject, body_text or body_html

        # Something was withheld, so everything DISPLAYED is resolved again over
        # the caller's view, through the same function, and the real error is
        # replaced with one that quotes nothing.
        if recipient_error is not None:
            recipient_error = UNVERIFIABLE_ERROR
        try:
            visible = resolve_email_payload_from_properties(
                operation_type=op, run=run, target_properties=visible_properties
            )
            recipients = visible.recipient_addresses
            subject = visible.subject
            body = visible.body_text or visible.body_html
        except OperationValidationError:
            # A redaction can make this resolution fail where the real one
            # succeeded -- a withheld address is not an address. That is a display
            # outcome, not a payload verdict, so it must NOT set recipient_error:
            # claiming a working run is broken would be its own defect.
            recipients = []
            subject, body_text, body_html = source_subject_and_body(
                run.parameters or {}, visible_properties
            )
            body = body_text or body_html
        return op, recipient_error, recipients, subject, body

    resolved = in_recorded_scope(run, _resolve_preview, session=session)
    if resolved is None:
        return None
    op, recipient_error, recipients, subject, body = resolved
    provider = adapter_provider(op)
    # A pending run has no approver yet; the viewer is the one about to
    # approve it, so their sender identity is the one a send would use. A
    # service-account viewer has no personal identity to preview, and the
    # tenant default it would fall back to is exactly what it would send
    # from -- so its 403 from parse_actor is the right answer here, not an
    # error for a read-only preview.
    acting_user_id = resolve_acting_user_id(run)
    if acting_user_id is None:
        try:
            acting_user_id = parse_actor(user)
        except HTTPException:
            acting_user_id = None
    return {
        "provider": provider or "resend",
        "from_address": resolve_email_sender(
            session,
            tenant_id=run.tenant_id,
            acting_user_id=acting_user_id,
            provider=provider,
            adapter_config=op.adapter_config or {},
        ),
        "to": recipients,
        "subject": subject,
        "body": body,
        "recipient_error": recipient_error,
    }
