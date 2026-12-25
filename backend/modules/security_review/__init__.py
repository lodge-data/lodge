"""Security review aggregator (M11).

One-stop rollup of every active capability surface in a tenant
that an auditor needs to inventory: service accounts, API keys,
webhook subscriptions, asset share links, embed tokens, audit
destinations.

The collected report is consumed by ``GET /admin/security-review``
and serves three operator workflows:

1. Pre-rotation audit — "what currently has programmatic or
   capability-URL access to our data?" Used immediately before a
   secret rotation, an OIDC migration, or a tenant offboarding.
2. SOC 2 evidence — auditors ask "show me every active service
   account / webhook / public link." Pre-M11 they had to query
   each surface separately. The rollup is one JSON dump per
   tenant.
3. Incident triage — when a key leaks, the rollup gives the
   on-call admin a single screen to revoke from rather than
   hopping between four admin pages.
"""

from backend.modules.security_review.service import (
    CategorySummary,
    SecurityReviewReport,
    collect_security_review,
    empty_security_review,
)

__all__ = [
    "CategorySummary",
    "SecurityReviewReport",
    "collect_security_review",
    "empty_security_review",
]
