"""Lodge's egress policy: per-conversation approvals and the project allowlist.

The transport guard underneath it (parsing, private-network refusal, redirect
and connected-peer checks) is tested in the ``lodge_egress`` package.

The properties worth protecting: sandboxed code cannot reach the app's
own network, cannot reach a host the operator never approved, and an
unattended run cannot wander off the project allowlist just because
nobody is there to say no.
"""

import uuid

import pytest

from backend.core.sandbox import egress

pytestmark = pytest.mark.unit


@pytest.fixture
def conversation_id() -> str:
    return str(uuid.uuid4())


@pytest.fixture
def public_dns(monkeypatch):
    """Treat every hostname as publicly routable unless a test says otherwise."""
    monkeypatch.setattr(egress, "resolve_is_public", lambda host: True)


def test_a_name_resolving_into_the_private_network_is_refused(monkeypatch, conversation_id) -> None:
    """The standard SSRF shape: an external-looking name pointed at the
    metadata service. Refused outright rather than offered for approval --
    an operator should never be asked to approve this."""
    monkeypatch.setattr(egress, "resolve_is_public", lambda host: False)

    decision = egress.authorize(
        "https://totally-normal.example.com/x",
        conversation_id=conversation_id,
        unattended=False,
    )
    assert decision.outcome == egress.REFUSE
    assert decision.allowed is False
    assert "private network" in decision.reason


def test_unknown_host_prompts_when_an_operator_is_present(
    redis_client, public_dns, conversation_id
) -> None:
    decision = egress.authorize(
        "https://uwbadgers.com/roster",
        conversation_id=conversation_id,
        unattended=False,
    )
    assert decision.outcome == egress.PROMPT
    assert decision.host == "uwbadgers.com"


def test_approved_host_passes_silently_for_the_rest_of_the_chat(
    redis_client, public_dns, conversation_id
) -> None:
    egress.allow_for_conversation(conversation_id, "uwbadgers.com")

    decision = egress.authorize(
        "https://uwbadgers.com/roster/2024-25",
        conversation_id=conversation_id,
        unattended=False,
    )
    assert decision.allowed is True


def test_approval_does_not_leak_to_another_chat(redis_client, public_dns, conversation_id) -> None:
    egress.allow_for_conversation(conversation_id, "uwbadgers.com")

    other = egress.authorize(
        "https://uwbadgers.com/roster",
        conversation_id=str(uuid.uuid4()),
        unattended=False,
    )
    assert other.outcome == egress.PROMPT


def test_approval_does_not_cover_a_sibling_host(redis_client, public_dns, conversation_id) -> None:
    """Exact hostname, deliberately. Approving a site must not approve
    every host under its registrable domain -- deriving that owner needs
    a public suffix list this does not have."""
    egress.allow_for_conversation(conversation_id, "uwbadgers.com")

    decision = egress.authorize(
        "https://cdn.uwbadgers.com/x",
        conversation_id=conversation_id,
        unattended=False,
    )
    assert decision.outcome == egress.PROMPT


def test_project_allowlist_passes_without_a_prompt(
    redis_client, public_dns, conversation_id
) -> None:
    decision = egress.authorize(
        "https://uwbadgers.com/roster",
        conversation_id=conversation_id,
        unattended=False,
        project_allowlist=frozenset({"uwbadgers.com"}),
    )
    assert decision.allowed is True
    assert decision.reason == "project allowlist"


# --- unattended runs ----------------------------------------------------


def test_unattended_run_refuses_instead_of_prompting(
    redis_client, public_dns, conversation_id
) -> None:
    """AUTO diverges from the general permission rail on purpose: there
    is nobody to ask, and a scheduled job that can reach any host is how
    a crawl turns into an exfiltration path."""
    decision = egress.authorize(
        "https://uwbadgers.com/roster",
        conversation_id=conversation_id,
        unattended=True,
    )
    assert decision.outcome == egress.REFUSE
    assert "project allowlist" in decision.reason


def test_unattended_run_still_honours_the_project_allowlist(
    redis_client, public_dns, conversation_id
) -> None:
    decision = egress.authorize(
        "https://uwbadgers.com/roster",
        conversation_id=conversation_id,
        unattended=True,
        project_allowlist=frozenset({"uwbadgers.com"}),
    )
    assert decision.allowed is True


def test_an_unattended_turn_reuses_its_own_conversations_approvals(
    redis_client, public_dns, conversation_id
) -> None:
    """Approvals are conversation-scoped, so an unattended turn in a chat
    that already cleared a host does not re-refuse it."""
    egress.allow_for_conversation(conversation_id, "uwbadgers.com")

    decision = egress.authorize(
        "https://uwbadgers.com/roster",
        conversation_id=conversation_id,
        unattended=True,
    )
    assert decision.allowed is True


def test_a_scheduled_runs_own_conversation_starts_with_nothing(
    redis_client, public_dns, conversation_id
) -> None:
    """The case that matters for scheduled work: a host approved in the
    operator's chat must not widen what a *different* conversation --
    which is what a scheduled run gets -- may reach."""
    egress.allow_for_conversation(conversation_id, "uwbadgers.com")

    decision = egress.authorize(
        "https://uwbadgers.com/roster",
        conversation_id=str(uuid.uuid4()),
        unattended=True,
    )
    assert decision.outcome == egress.REFUSE


# --- storage ------------------------------------------------------------


def test_redis_failure_denies_rather_than_grants(monkeypatch, public_dns, conversation_id) -> None:
    """Opposite of the approval listener check: failing open here would
    hand out access, not merely re-ask for it."""

    def boom():
        raise RuntimeError("redis down")

    monkeypatch.setattr(egress.redis_client, "get_redis", boom)
    assert egress.is_allowed_for_conversation(conversation_id, "uwbadgers.com") is False


def test_clearing_a_conversation_drops_its_approvals(redis_client, conversation_id) -> None:
    egress.allow_for_conversation(conversation_id, "uwbadgers.com")
    assert egress.allowed_hosts(conversation_id) == {"uwbadgers.com"}

    egress.clear_conversation(conversation_id)
    assert egress.allowed_hosts(conversation_id) == set()
