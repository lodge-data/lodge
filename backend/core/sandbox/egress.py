"""Operator-gated network egress for sandboxed agent code.

The transport guard (private-network refusal, per-hop redirect authorization,
connected-peer checks, capped bodies) is the ``lodge_egress`` package. This
module is Lodge's policy on top of it: which public hosts a conversation, a
project, or an unattended run may reach.

The ``run_python`` sandbox runs under ``bwrap --unshare-all``, which
includes the network namespace: authored code has no sockets at all.
That is the right default and this module does not weaken it. Instead of
opening the namespace, egress becomes an explicit RPC over a unix socket
bound into the jail, brokered here.

Keeping the namespace closed is the whole point. A proxy inside a
network namespace can be reached directly by any code that gets past the
in-process guardrails -- and authored code *can* get past them, via
``open.__globals__``. With no namespace there is nothing to reach: the
one socket is the only way out, and it speaks a structured request whose
URL is a field this module parses, not a CONNECT line it has to trust.

Authorization is per host, per conversation:

- A host already approved for this conversation passes silently.
- A host on the project allowlist passes silently, in any mode.
- Anything else raises an operator approval naming the host and the
  reason, and the calling tool blocks until it is answered.

*Exact hostname*, not registrable domain. Reducing ``a.b.example.co.uk``
to an owner is a public-suffix problem, and there is no PSL dependency
here; a naive two-label split would silently approve every site under
``co.uk``. Hostname matching costs one prompt per host on a crawl and
cannot over-approve.

AUTO mode is the deliberate exception to the general permission rail.
Everywhere else AUTO means "apply without asking", but an unattended run
has nobody to ask, and a scheduled job that can reach any host it likes
is how a crawl becomes an exfiltration path. Under AUTO the project
allowlist is the whole authority: on it or refused, never a prompt.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, cast

from lodge_egress import parse_target, resolve_is_public

import backend.core.clients.redis as redis_client
from backend.core.conversation_runtime import conversation_runtime_key

# Conversation-scoped approvals live as long as the chat's other session
# approvals. Long enough that a crawl never re-prompts for a host it
# already cleared, short enough that a stale grant does not outlive the
# work it was granted for.
_ALLOW_TTL_SECONDS: Final = 24 * 60 * 60

ALLOW: Final = "allow"
PROMPT: Final = "prompt"
REFUSE: Final = "refuse"


@dataclass(frozen=True)
class EgressDecision:
    outcome: str
    host: str
    reason: str = ""

    @property
    def allowed(self) -> bool:
        return self.outcome == ALLOW


def authorize(
    url: str,
    *,
    conversation_id: str,
    unattended: bool,
    project_allowlist: frozenset[str] = frozenset(),
) -> EgressDecision:
    """Decide whether a fetch may proceed, needs an operator, or is refused.

    Returns a decision instead of raising for policy outcomes so the
    caller owns the prompt: this module has no way to reach an operator
    and must not pretend otherwise.
    """
    host = parse_target(url)

    if not resolve_is_public(host):
        return EgressDecision(
            outcome=REFUSE,
            host=host,
            reason=(
                f"{host} resolves inside the private network. Sandboxed code "
                "may only reach public hosts, and this is refused rather than "
                "offered for approval."
            ),
        )

    if host in project_allowlist:
        return EgressDecision(outcome=ALLOW, host=host, reason="project allowlist")

    if is_allowed_for_conversation(conversation_id, host):
        return EgressDecision(outcome=ALLOW, host=host, reason="approved in this chat")

    if unattended:
        return EgressDecision(
            outcome=REFUSE,
            host=host,
            reason=(
                f"{host} is not on the project allowlist and this run has no "
                "operator to ask. Add the host to the project allowlist to let "
                "scheduled runs reach it."
            ),
        )

    return EgressDecision(
        outcome=PROMPT,
        host=host,
        reason=f"{host} has not been approved for this chat",
    )


def allow_for_conversation(conversation_id: str, host: str) -> None:
    """Remember an approval for the rest of this chat."""
    client = redis_client.get_redis()
    key = _allow_key(conversation_id)
    pipe = client.pipeline()
    pipe.sadd(key, host)
    pipe.expire(key, _ALLOW_TTL_SECONDS)
    pipe.execute()


def is_allowed_for_conversation(conversation_id: str, host: str) -> bool:
    try:
        return bool(redis_client.get_redis().sismember(_allow_key(conversation_id), host))
    except Exception:
        # Fail closed. Unlike the approval listener check, a redis error
        # here would grant access rather than merely re-ask for it.
        return False


def allowed_hosts(conversation_id: str) -> set[str]:
    raw = cast(
        set[Any],
        redis_client.get_redis().smembers(_allow_key(conversation_id)) or set(),
    )
    return {item.decode() if isinstance(item, bytes) else str(item) for item in raw}


def clear_conversation(conversation_id: str) -> None:
    redis_client.get_redis().delete(_allow_key(conversation_id))


def _allow_key(conversation_id: str) -> str:
    return conversation_runtime_key("agent:egress:allow", conversation_id)
