"""One capability check for every agent tool that gates on project authority.

An agent tool performs no authorization of its own beyond what it calls, so the
check at the top of a tool action IS the whole gate. That makes two mistakes
cheap to repeat, and both have already happened in this codebase:

* Gating the agent on a DIFFERENT capability from the human route that performs
  the same act. In the asset-lifecycle tool, for example, one generic
  capability would let a custom role archive through the agent what the UI
  refuses. The rule is that an agent write gates on the capability the human
  write gates on -- a separate ``agent.*`` vocabulary would be a bypass by
  construction.
* Resolving authorization from a bare user id. ``resolve_project_authz`` only
  compares tenants when it is handed an ``AuthUser``, so a check evaluated from a
  user id would skip the tenant predicate entirely. Requiring the AuthUser BEFORE
  resolving is what closes that, and doing it here means each tool cannot forget.

Tools used to ask ``effective_role(...) != "admin"`` or compare ``ROLE_RANK``,
which cannot express "may retune matching but may not read entity data" and left
the agent surface invisible to the route population contract. Ask for the
capability the sibling human route names instead.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.auth.base import AuthUser
from backend.core.authz.capabilities import KNOWN_CAPABILITIES, UnknownCapabilityError


class AgentProjectAccessError(ValueError):
    """The acting user does not hold a capability the tool action requires.

    A ``ValueError`` subclass because every current caller already surfaces
    ``ValueError`` as a tool-visible refusal. Being a distinct type means a
    caller that wants to tell "you may not" apart from "you called me wrong"
    can, without every tool having to parse a message.
    """


def project_capabilities_or_none(
    session: Any,
    project_id: uuid.UUID,
    auth_user: AuthUser | None,
    *capabilities: str,
) -> frozenset[str] | None:
    """The acting user's capability set, or ``None`` if they lack any of these.

    Returns the full set rather than a bool so a caller that also needs to make
    redaction decisions has it without resolving twice.
    """
    unknown = sorted(set(capabilities) - set(KNOWN_CAPABILITIES))
    if unknown:
        # A tool naming a capability the catalog does not define would otherwise
        # fail closed and read as a permissions bug. Same reasoning as
        # verify_project_capability, and the reason the lifecycle tool's per-kind map is
        # validated at import time.
        raise UnknownCapabilityError(f"Unknown capability: {unknown}")
    if auth_user is None:
        return None
    from backend.core.authz.resolver import resolve_project_authz

    authz = resolve_project_authz(session, project_id, auth_user)
    if authz is None:
        return None
    if not all(authz.can(capability) for capability in capabilities):
        return None
    return authz.capabilities


def require_project_capabilities(
    session: Any,
    project_id: uuid.UUID,
    auth_user: AuthUser | None,
    *capabilities: str,
    action: str,
) -> frozenset[str]:
    """Assert the acting user holds every capability, or raise.

    ``action`` names the tool action in the refusal so the agent is told what it
    could not do, without being handed the internal capability vocabulary -- the
    same reasoning as the lifecycle tool's pinned rejection message. It is a bare
    infinitive verb phrase ("read transforms", "correct ontology data"): both
    refusals below splice it in after "to".
    """
    if auth_user is None:
        raise AgentProjectAccessError(f"authenticated user context is required to {action}")
    held = project_capabilities_or_none(session, project_id, auth_user, *capabilities)
    if held is None:
        raise AgentProjectAccessError(f"You do not have permission to {action} in this project")
    return held
