"""Shared capability-token lifecycle primitives.

The two consumers (embeds and share links) share
the same security-critical pattern:

  1. plaintext token → SHA-256 hash storage (token plaintext
     never recoverable from DB)
  2. timing-safe verify via ``hmac.compare_digest``
  3. atomic conditional UPDATE for ``view_count`` enforcement
     (no SELECT-then-UPDATE overshoot race)
  4. anti-enumeration single-error-class for failure paths

The lifecycle FLOW is the same; what differs across
consumers is the model class, prefix, and allowlist. The
lifecycle helpers themselves stay separate (per-feature
service modules) so each can carry its own typed model
references; the security-critical primitives that MUST stay
in lockstep are extracted here so a future fix lands once.
"""

from backend.modules.tokens.atomic_view_cap import bump_view_count_atomically

__all__ = ["bump_view_count_atomically"]
