"""The "Built with Lodge" badge: an app's referral code and whether it shows.

Every hosted app gets one badge row the first time it is published (or its
badge setting is saved). The row's referral code is what the badge link
carries to Lodge signup; :func:`resolve_referral_code` turns a code a signup
brings back into the organization and app that sent it.
"""

from __future__ import annotations

import re
import secrets
import uuid
from dataclasses import dataclass

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import Insert, insert
from sqlmodel import Session, col, select

from backend.core.utils.datetime import utc_now
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.public_app_badges import REFERRAL_CODE_PATTERN, PublicAppBadge

_REFERRAL_CODE = re.compile(REFERRAL_CODE_PATTERN)
#: The campaign tags a badge's managers may set.
CAMPAIGN_TAGS = ("utm_source", "utm_campaign")


@dataclass(frozen=True)
class BadgeView:
    """What a public app page needs to render the badge."""

    shown: bool
    #: ``None`` when the app has no badge row yet: the link then carries no code.
    referral_code: str | None
    #: The link's ``utm_source``; ``None`` for the default, ``built_with_lodge``.
    utm_source: str | None = None
    #: The link's ``utm_campaign``; ``None`` for the default, the app's id.
    utm_campaign: str | None = None


@dataclass(frozen=True)
class ReferralSource:
    """The organization and app a referral code names."""

    tenant_id: uuid.UUID | None
    app_workspace_id: uuid.UUID


def new_referral_code() -> str:
    return f"lr_{secrets.token_hex(8)}"


def is_referral_code(value: str) -> bool:
    return bool(_REFERRAL_CODE.fullmatch(value))


def _new_badge_insert(workspace: AppWorkspace, *, shown: bool) -> Insert:
    now = utc_now()
    return insert(PublicAppBadge).values(
        id=uuid.uuid4(),
        tenant_id=workspace.tenant_id,
        app_workspace_id=workspace.id,
        referral_code=new_referral_code(),
        shown=shown,
        created_at=now,
        updated_at=now,
    )


def create_badge_if_missing(session: Session, workspace: AppWorkspace) -> None:
    """Give the app a badge row, with a new code and shown, unless it has one.

    Safe against a concurrent first publish: the insert yields to an existing
    row. The caller owns the commit.
    """

    session.execute(
        _new_badge_insert(workspace, shown=True).on_conflict_do_nothing(
            index_elements=["app_workspace_id"]
        )
    )


def ensure_badge(session: Session, workspace: AppWorkspace) -> PublicAppBadge:
    """The app's badge row, created first when it has none. The caller owns the commit."""

    create_badge_if_missing(session, workspace)
    return session.scalars(
        select(PublicAppBadge).where(col(PublicAppBadge.app_workspace_id) == workspace.id)
    ).one()


def set_badge(
    session: Session,
    workspace: AppWorkspace,
    *,
    shown: bool,
    campaign: dict[str, str | None] | None = None,
) -> PublicAppBadge:
    """Show or hide the app's badge and set its campaign tags in one write.

    ``campaign`` holds only the tags to change (``utm_source``,
    ``utm_campaign``); a ``None`` value restores that tag's default and a tag
    left out keeps its value. The caller owns the commit.
    """

    tags = dict(campaign or {})
    unknown = set(tags) - set(CAMPAIGN_TAGS)
    if unknown:
        raise ValueError(f"Unknown badge campaign tags: {sorted(unknown)}")
    statement = (
        _new_badge_insert(workspace, shown=shown)
        .values(**tags)
        .on_conflict_do_update(
            index_elements=["app_workspace_id"],
            set_={"shown": shown, **tags, "updated_at": func.clock_timestamp()},
        )
        .returning(PublicAppBadge)
    )
    return session.scalars(statement, execution_options={"populate_existing": True}).one()


def badge_view(session: Session, app_workspace_id: uuid.UUID) -> BadgeView:
    """The app's badge. An app with no row yet shows it (the default) with no code."""

    row = session.execute(
        select(
            PublicAppBadge.shown,
            PublicAppBadge.referral_code,
            PublicAppBadge.utm_source,
            PublicAppBadge.utm_campaign,
        ).where(col(PublicAppBadge.app_workspace_id) == app_workspace_id)
    ).first()
    if row is None:
        return BadgeView(shown=True, referral_code=None)
    return BadgeView(
        shown=bool(row.shown),
        referral_code=row.referral_code,
        utm_source=row.utm_source,
        utm_campaign=row.utm_campaign,
    )


def resolve_referral_code(session: Session, code: str) -> ReferralSource | None:
    """The organization and app ``code`` names, or ``None`` for any unknown or malformed code.

    Runs without a tenant (a public signup), so it sees every tenant's rows.
    """

    if not is_referral_code(code):
        return None
    row = session.execute(
        select(PublicAppBadge.tenant_id, PublicAppBadge.app_workspace_id).where(
            col(PublicAppBadge.referral_code) == code
        )
    ).first()
    if row is None:
        return None
    return ReferralSource(tenant_id=row.tenant_id, app_workspace_id=row.app_workspace_id)


__all__ = [
    "CAMPAIGN_TAGS",
    "BadgeView",
    "ReferralSource",
    "badge_view",
    "create_badge_if_missing",
    "ensure_badge",
    "is_referral_code",
    "new_referral_code",
    "resolve_referral_code",
    "set_badge",
]
