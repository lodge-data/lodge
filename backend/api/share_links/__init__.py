"""Share-link API package."""

from backend.api.share_links.admin import admin_router, issue_share, list_shares, revoke_share
from backend.api.share_links.public import public_router, redeem_share
from backend.api.share_links.schemas import (
    ShareLinkIssueRequest,
    ShareLinkIssueResponse,
    ShareLinkListEntry,
    ShareLinkRedeemResponse,
)

__all__ = [
    "ShareLinkIssueRequest",
    "ShareLinkIssueResponse",
    "ShareLinkListEntry",
    "ShareLinkRedeemResponse",
    "admin_router",
    "issue_share",
    "list_shares",
    "public_router",
    "redeem_share",
    "revoke_share",
]
