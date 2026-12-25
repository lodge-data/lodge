"""Per-comment ``@mention`` extraction and notification.

Surface lives next to :mod:`backend.modules.comments.service` because
mentions only make sense in the comment domain — but the extraction
helper is pure (regex-only) and could be reused by a future
"@mentions in notes" or "@mentions in transform docstrings" feature
without touching the service.

Mention syntax (v1):
  ``@<token>`` where ``<token>`` matches ``[A-Za-z0-9._-]+``.
  Resolution: ``token`` is compared (case-insensitive) against the
  email local-part of every project member (and the project owner).

  This is deliberately NOT a hard parser — bare ``@`` and ``@@``
  produce no token; the regex matches only the trailing identifier
  characters. ``"email me @ alice@example.com"`` mentions ``alice``
  exactly once (the ``@example`` falls into the second match but
  resolves to a different — likely non-existent — token).

Resolution rules:
  - Token resolves only against project members + the project owner;
    arbitrary platform users are NEVER notified by accident even if
    their localpart appears in the body.
  - Token-collision (multiple project members share a localpart):
    the token is silently dropped and a debug log emitted. Better
    "no notification" than "wrong person notified" — the frontend
    autocomplete will steer authors toward unique tokens.
  - Self-mentions are filtered at the edge — the author never gets
    a notification for mentioning themselves.

Notification model:
  - One :class:`DomainEvent` per comment-mention round (verb
    ``comment.mentioned``), payload identifies the comment + a body
    excerpt + the mention count.
  - One :class:`Notification` row per RECIPIENT (direct in_app),
    bypassing the subscription matcher. The verb is in
    :data:`backend.modules.notifications.dispatch.OWNER_ONLY_VERBS`
    so a third party with a wildcard subscription on the project
    can't tail other people's mentions.
  - Edit semantics: only NEWLY mentioned users (mentioned in the
    new body but not the old) fire notifications. Re-mentions of
    the same user across edits stay silent — matches GitHub /
    Linear / Slack.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from typing import Optional

from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.assets.comments import AssetComment
from backend.models.communications.notifications import (
    Notification,
    notification_event_fields,
)
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.permissions.members import membership_tenant
from backend.modules.permissions.tenant_clause import tenant_clause

logger = logging.getLogger(__name__)


MENTION_VERB = "comment.mentioned"

# Bounded body excerpt for the notification payload. The inbox
# renders this as "Mark mentioned you in: <excerpt>"; longer than
# this overflows the inbox row, and the recipient will follow the
# clickthrough to the comment for the full text.
_BODY_EXCERPT_LEN = 256

# Token character class kept conservative: alphanumerics + dot +
# underscore + hyphen. Email local-parts technically allow more
# (``+``, ``%`` per RFC 5321), but those characters double as
# punctuation in prose ("you @bob+carol"), so excluding them avoids
# false-positive mentions on every "+1" the user types.
#
# ``{1,64}`` upper bound matches RFC 5321 §4.5.3.1's max email
# local-part length and stops a "@" + 16-KiB-of-letters body from
# producing a single 16 KiB token that pollutes log lines and
# pointlessly hits the dict lookup on every match attempt.
_MENTION_RE = re.compile(r"@([A-Za-z0-9._-]{1,64})")


def extract_mention_tokens(body: str) -> set[str]:
    """Pure extraction: find every ``@<token>`` candidate in ``body``.

    Returns a set of lowercased tokens (no leading ``@``). Empty /
    ``None`` body returns an empty set. Duplicates collapse — the
    notification fires once per RECIPIENT, not once per occurrence.
    """
    if not body:
        return set()
    return {m.group(1).lower() for m in _MENTION_RE.finditer(body)}


@dataclass(frozen=True)
class MentionableUser:
    """One project member or owner annotated for the autocomplete UI.

    ``mention_token`` is ``None`` when the user's email local-part
    collides with another active project member's local-part — the
    frontend should render the row but disable @-mention insertion
    for it (matching the resolver's "ambiguous → silently dropped"
    rule in :func:`resolve_tokens_to_users`).

    Email is intentionally NOT part of this DTO. The picker only
    needs ``display_name`` + ``mention_token`` to function; the
    project's compliance surfaces (HIPAA/FERPA/ITAR) make
    viewer-level email exposure a posture cost we can avoid.
    Disambiguation between two users sharing a display_name is a
    project-admin concern resolved by editing display names — not
    a viewer-level UX problem we solve by leaking emails.
    """

    user_id: uuid.UUID
    display_name: str
    mention_token: Optional[str]


def list_mentionable_users(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[MentionableUser]:
    """Return the project's @-mentionable users (members + owner),
    sorted display-name-then-id for stable rendering.

    The same directory data the resolver uses for token → user_id
    matching, surfaced as a list for the frontend autocomplete.
    Inactive users are filtered out (they can't receive mentions
    per the resolver, so they shouldn't appear in the picker).
    Collisions are annotated via ``mention_token=None`` so the UI
    can disable insertion for the affected rows rather than letting
    a user pick someone the resolver will silently drop.
    """
    by_token = _load_mention_directory(session, project_id=project_id, tenant_id=tenant_id)
    if not by_token:
        return []
    # Flatten + sort in Python from the directory data we already
    # loaded — no second DB round-trip. The directory's filtering
    # invariants (active + valid email) carry through.
    seen: set[uuid.UUID] = set()
    flat: list[tuple[User, Optional[str]]] = []
    for tok, users in by_token.items():
        # Ambiguous tokens emit ``None`` so the UI disables insertion
        # for every row mapped to them — neither user is mentionable.
        token = None if len(users) > 1 else tok
        for u in users:
            if u.id in seen:
                continue
            seen.add(u.id)
            flat.append((u, token))
    flat.sort(key=lambda pair: (pair[0].display_name, str(pair[0].id)))
    return [
        MentionableUser(
            user_id=u.id,
            display_name=u.display_name,
            mention_token=token,
        )
        for u, token in flat
    ]


def _load_mention_directory(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
) -> dict[str, list[User]]:
    """Shared internal helper: build the (lowercased-localpart →
    active User rows) directory.

    Returns the User rows themselves (not just IDs) so callers can
    surface display names without a second round-trip. Tenant-scoped
    on every leg of the join — ``ProjectMember`` membership query,
    ``Project.owner_id`` lookup, AND the final ``User`` hydration —
    so a tenant-backfill rollback with stale NULL-tenant rows on any one
    table can't bleed cross-tenant data into the resolver.

    Users with ``mention_notifications_enabled=False`` are filtered
    out at the SQL boundary. Filtering here — at the
    shared directory loader — means opt-out applies BOTH to the
    resolver (no notification fires) AND to the mentionable-users
    picker (no row to pick). A picker entry that the resolver would
    silently drop is exactly the "tease that fails" UX we want to
    avoid; one filter, two surfaces, identical semantics.
    """
    member_user_ids = set(
        session.scalars(
            select(ProjectMember.user_id).where(
                ProjectMember.project_id == project_id,
                tenant_clause(
                    ProjectMember.tenant_id, membership_tenant(session, project_id, tenant_id)
                ),
            )
        )
    )
    owner_id = session.scalar(
        select(Project.owner_id).where(
            Project.id == project_id,
            col(Project.tenant_id).is_(None)
            if tenant_id is None
            else Project.tenant_id == tenant_id,
        )
    )
    if owner_id is not None:
        member_user_ids.add(owner_id)
    if not member_user_ids:
        return {}
    # Tenant filter on the User hydration is defense-in-depth: the
    # ids in member_user_ids came from already-tenant-filtered
    # tables, but enforcing the same predicate at the User level
    # makes the invariant impossible to bypass via a mid-request
    # tenant migration or schema drift on either upstream table.
    rows = session.scalars(
        select(User).where(
            col(User.id).in_(member_user_ids),
            col(User.tenant_id).is_(None) if tenant_id is None else User.tenant_id == tenant_id,
            User.mention_notifications_enabled.is_(True),  # type: ignore[union-attr]
        )
    )
    by_token: dict[str, list[User]] = {}
    for u in rows:
        if not u.is_active:
            continue
        if "@" not in u.email:
            # Defensive — User.email is required + unique; this branch
            # exists for a malformed seeded row, not normal traffic.
            continue
        local = u.email.split("@", 1)[0].lower()
        by_token.setdefault(local, []).append(u)
    return by_token


def resolve_tokens_to_users(
    session: Session,
    *,
    tokens: set[str],
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
    exclude_user_id: Optional[uuid.UUID] = None,
) -> set[uuid.UUID]:
    """Resolve a set of pre-extracted lowercase ``@<token>`` strings
    to project-member user IDs.

    Split out from :func:`resolve_mentions_to_users` so callers that
    already have token sets in hand (e.g. the edit path comparing
    new vs old body) don't have to round-trip the body through the
    regex twice. Empty ``tokens`` short-circuits to ``set()`` with
    zero DB load.

    ``exclude_user_id`` is applied AFTER resolution so the author
    can still be removed from a co-mention without changing the
    member-roster query shape.
    """
    if not tokens:
        return set()
    by_token = _load_mention_directory(session, project_id=project_id, tenant_id=tenant_id)
    if not by_token:
        return set()
    resolved: set[uuid.UUID] = set()
    for tok in tokens:
        matches = by_token.get(tok)
        if not matches:
            continue
        if len(matches) > 1:
            logger.debug(
                "mention token %r ambiguous on project %s (%d candidates); skipping",
                tok,
                project_id,
                len(matches),
            )
            continue
        uid = matches[0].id
        if exclude_user_id is not None and uid == exclude_user_id:
            continue
        resolved.add(uid)
    return resolved


def resolve_mentions_to_users(
    session: Session,
    *,
    body: str,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
    exclude_user_id: Optional[uuid.UUID] = None,
) -> set[uuid.UUID]:
    """Convenience wrapper: extract tokens from ``body``, resolve to
    user IDs scoped to the project's members + owner.

    Equivalent to ``resolve_tokens_to_users(extract_mention_tokens(body), …)``.
    The two-step form is the default for the post-comment path; the
    edit path uses :func:`resolve_tokens_to_users` directly so it can
    diff token sets without paying for the resolution work twice.
    """
    return resolve_tokens_to_users(
        session,
        tokens=extract_mention_tokens(body),
        project_id=project_id,
        tenant_id=tenant_id,
        exclude_user_id=exclude_user_id,
    )


def _strip_opted_out_recipients(
    session: Session,
    recipient_ids: set[uuid.UUID],
) -> set[uuid.UUID]:
    """Defense-in-depth filter: drop user_ids whose
    ``mention_notifications_enabled=False`` from the recipient set
    BEFORE notification rows land.

    Normally :func:`resolve_tokens_to_users` already filters at the
    SQL boundary via :func:`_load_mention_directory`, but a caller
    that builds ``recipient_ids`` outside that path (e.g. a future
    bulk-mention or notify-all-members feature) would otherwise
    page opted-out users. The opt-out is a user contract, not a
    resolver-internal detail — enforce it at the dispatch boundary
    too so an off-path caller can't bypass it.
    """
    if not recipient_ids:
        return recipient_ids
    opted_out = set(
        session.scalars(
            select(User.id).where(
                col(User.id).in_(recipient_ids),
                User.mention_notifications_enabled.is_(False),  # type: ignore[union-attr]
            )
        )
    )
    return recipient_ids - opted_out


def notify_mention_recipients(
    session: Session,
    *,
    comment: AssetComment,
    recipient_ids: set[uuid.UUID],
) -> int:
    """Emit one ``comment.mentioned`` :class:`DomainEvent` plus one
    in_app :class:`Notification` per recipient.

    Caller owns the transaction. Returns the number of Notification
    rows added (zero when ``recipient_ids`` is empty).

    The verb is in :data:`OWNER_ONLY_VERBS` so the dispatcher's
    subscription matcher does NOT fan this event out beyond the
    direct recipients. Email/Slack delivery for mention recipients
    is not yet wired up — only the in_app surface ships here, matching
    the saved-search-alerts precedent.
    """
    if not recipient_ids:
        return 0
    # Defense-in-depth: even though resolve_tokens_to_users filters
    # opted-out users at the SQL boundary, a future caller that
    # builds ``recipient_ids`` off-path (bulk import, hand-built
    # set, fan-out from a webhook) would otherwise page users who
    # opted out. The opt-out is a user contract, not a resolver-
    # internal detail — enforce it at every dispatch boundary.
    recipient_ids = _strip_opted_out_recipients(session, recipient_ids)
    if not recipient_ids:
        return 0
    body = comment.body or ""
    # Slice on Python str (codepoint) boundaries. Trailing whitespace
    # rstrip handles the common "split mid-grapheme-cluster" symptom
    # without pulling in a unicode-segmentation dependency — for the
    # 256-char inbox preview, any imperfection at the boundary lives
    # at the END of the excerpt and gets truncated by the UI anyway.
    excerpt = body[:_BODY_EXCERPT_LEN].rstrip()
    payload = {
        "comment_id": str(comment.id),
        "asset_kind": comment.asset_kind,
        "asset_id": str(comment.asset_id),
        "body_excerpt": excerpt,
        "mention_count": len(recipient_ids),
    }
    event = build_domain_event(
        actor_id=comment.author_id,
        verb=MENTION_VERB,
        asset_kind=comment.asset_kind,
        asset_id=comment.asset_id,
        project_id=comment.project_id,
        tenant_id=comment.tenant_id,
        payload=payload,
    )
    publish_and_persist(session, event)
    for uid in recipient_ids:
        notif = Notification(**notification_event_fields(event), user_id=uid, delivery="in_app")
        session.add(notif)
    session.flush()
    return len(recipient_ids)


__all__ = [
    "MENTION_VERB",
    "MentionableUser",
    "extract_mention_tokens",
    "list_mentionable_users",
    "notify_mention_recipients",
    "resolve_mentions_to_users",
    "resolve_tokens_to_users",
]
