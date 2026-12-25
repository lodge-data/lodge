"""Proof that a person just signed in again with their personal sign-in provider.

An account that signs in only with Google or Microsoft has no password to
type before a sensitive change. Instead it signs in with that provider again
(``backend.api.auth.external_signin``, intent ``reauth``) and comes back with
this proof: a signed token naming the account and the provider, valid for
ten minutes and good for one use.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from redis.exceptions import RedisError

from backend.core.auth import tokens
from backend.core.auth.tokens import RedisRevocationUnavailable
from backend.models.access.users import User

REAUTH_LIFETIME = timedelta(minutes=10)
_TOKEN_TYPE = "reauth"
_USED_PREFIX = "lodge:reauth-used:"


def issue_reauth_token(user: User, provider: str) -> str:
    """Proof that ``user`` just signed in again through ``provider``."""
    return tokens.create_auth_token(
        {
            "sub": str(user.id),
            "token_type": _TOKEN_TYPE,
            "provider": provider,
            "jti": uuid.uuid4().hex,
        },
        REAUTH_LIFETIME,
    )


async def consume_reauth_token(raw: str, user: User) -> bool:
    """Whether ``raw`` is an unused, unexpired proof for ``user``, using it up.

    The proof must name the provider the account signs in with. Using it is
    one atomic ``SET NX``, so two requests carrying the same proof cannot
    both pass. Raises :class:`RedisRevocationUnavailable` when the used-proof
    store cannot be reached.
    """
    payload = tokens.decode_auth_token(raw)
    if (
        not payload
        or payload.get("token_type") != _TOKEN_TYPE
        or payload.get("sub") != str(user.id)
        or payload.get("provider") != user.auth_provider
    ):
        return False
    try:
        redis = await tokens.get_redis()
        claimed = await redis.set(
            f"{_USED_PREFIX}{tokens.token_hash(raw)}",
            "1",
            ex=int(REAUTH_LIFETIME.total_seconds()),
            nx=True,
        )
    except RedisError as exc:
        raise RedisRevocationUnavailable("The used-proof store is unavailable") from exc
    return bool(claimed)


__all__ = ["REAUTH_LIFETIME", "consume_reauth_token", "issue_reauth_token"]
