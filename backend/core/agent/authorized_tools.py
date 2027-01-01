"""Execution-time authority for registered agent tools and nested SDK calls."""

import uuid

from backend.core.agent.credential_authority import credential_is_current
from backend.core.agent.delegation import (
    _PARTIAL_VISIBILITY_TOOLS,
    delegated_agent_tool_names,
)
from backend.core.agent.model_admission import agent_model_admission_scope
from backend.core.agent.tool_authority import TOOL_DOMAIN_CAPABILITIES
from backend.core.agent.tool_discovery import ToolWrapper
from backend.core.auth.acting_credential import acting_credential_scope
from backend.core.auth.base import AuthUser
from backend.core.auth.database_principal import database_principal
from backend.core.authz.memo import authz_memo_scope
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.library_context import personal_default_scope
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.permissions.unrestricted_reads import (
    caller_misses_only_private_items,
    unrestricted_project_read,
)


def agent_principal(session, user_id, auth_user=None):
    """Keep credential restrictions; derive identity only for trusted id callers."""
    if isinstance(auth_user, AuthUser):
        if auth_user.principal_kind != "user":
            return (
                auth_user
                if credential_is_current(session, auth_user)
                else AuthUser(user_id="", email="", display_name="")
            )
        try:
            row = session.get(User, uuid.UUID(auth_user.user_id))
        except ValueError:
            row = None
        if row is None or not row.is_active:
            return AuthUser(user_id="", email="", display_name="")
        if (
            auth_user.api_key_id is not None and row.tenant_id != auth_user.tenant_id
        ) or not credential_is_current(session, auth_user):
            return AuthUser(user_id="", email="", display_name="")
        # Tools share this principal. Narrow it in place so their action-level
        # gates cannot retain an administrator flag that dispatch revoked.
        auth_user.is_admin = auth_user.is_admin and row.is_admin
        auth_user.key_owner_is_admin = auth_user.key_owner_is_admin and row.is_admin
        auth_user.force_password_change = (
            auth_user.force_password_change or row.force_password_change
        )
        auth_user.tenant_id = row.tenant_id
        return auth_user
    identity = user_id if auth_user is None else auth_user
    if isinstance(identity, (str, uuid.UUID)):
        try:
            identity = uuid.UUID(str(identity))
        except ValueError:
            identity = None
        row = session.get(User, identity) if identity is not None else None
    else:
        row = identity
    if row is None or not row.is_active:
        return AuthUser(user_id="", email="", display_name="")

    return AuthUser(
        user_id=str(row.id),
        email=row.email,
        display_name=row.display_name,
        tenant_id=row.tenant_id,
        is_admin=row.is_admin,
    )


def raw_tool_allowed(session, project, caller, authz, tool):
    """Tools outside the governed set rely on row security alone.

    They need a caller for whom that is enough: nothing hidden, or only whole
    items that are private to someone else.
    """
    name = tool.name()
    if name in _PARTIAL_VISIBILITY_TOOLS:
        return True
    requirements = TOOL_DOMAIN_CAPABILITIES.get(name, frozenset())
    ontology = "ontology.data.read" in requirements or "ontology.data.write" in requirements
    assets = bool(
        requirements & {"asset.read.metadata", "asset.read.content", "asset.write.content"}
    )
    if not (ontology or assets):
        return caller_misses_only_private_items(session, project, caller)
    return unrestricted_project_read(
        session,
        project_id=project.id,
        caller=caller,
        authz=authz,
        ontology=ontology,
        assets=assets,
        private_items_hidden=True,
    )


def shell_authorized(session_factory, project_id, caller, conversation_id=None):
    with authz_memo_scope(), session_factory() as session:
        caller = agent_principal(session, None, caller)
        authz = resolve_project_authz(session, project_id, caller)
        allowed = authz is not None and {"agent.use", "agent.shell.use"} <= authz.capabilities
        if allowed and conversation_id is not None:
            from backend.core.agent.pipeline_read_evidence import require_conversation_reads

            project = session.get(Project, project_id)
            if project is None:
                return False
            with (
                tenant_scope(project.tenant_id),
                principal_scope(database_principal(caller)),
            ):
                require_conversation_reads(session, project_id, conversation_id)
        return allowed


class AuthorizedTool(ToolWrapper):
    """Recheck current authority immediately before dispatching the real tool."""

    def __init__(
        self,
        tool,
        *,
        session_factory,
        project_id,
        caller,
        model_admission=None,
        conversation_id=None,
    ):
        super().__init__(tool)
        self._session_factory = session_factory
        self._project_id = project_id
        self._caller = caller
        self._model_admission = model_admission
        self._conversation_id = conversation_id

    def stage_conversation_inputs(self, workdir):
        # Staging calls the same attachment gate as run_python; wrapping a tool
        # must preserve automatic shell input staging.
        return self._tool.stage_conversation_inputs(workdir)

    async def execute(self, tool_input):
        with authz_memo_scope():
            with self._session_factory() as session:
                caller = agent_principal(session, None, self._caller)
                authz = resolve_project_authz(session, self._project_id, caller)
                if (
                    authz is None
                    or "agent.use" not in authz.capabilities
                    or self.name()
                    not in delegated_agent_tool_names([self._tool], authz.capabilities)
                ):
                    return {"error": "Permission denied for this project tool."}
                project = session.get(Project, self._project_id)
                if project is None:
                    return {"error": "Permission denied for this project tool."}
                tenant = project.tenant_id
                principal = database_principal(caller)
                with tenant_scope(tenant), principal_scope(principal):
                    if not raw_tool_allowed(session, project, caller, authz, self._tool):
                        return {"error": "Permission denied for this project tool."}
            # The action-level gate must use this dispatch's fresh memo, never
            # an authorization decision cached by an enclosing agent turn.
            with (
                tenant_scope(tenant),
                principal_scope(principal),
                acting_credential_scope(caller),
                personal_default_scope(),
            ):
                from backend.core.agent.pipeline_read_evidence import pipeline_tool_read_scope

                with (
                    pipeline_tool_read_scope(
                        self._session_factory,
                        self._project_id,
                        self._invocation_context,
                        self._tool,
                    ) as evidence,
                    agent_model_admission_scope(
                        self._session_factory,
                        project_id=self._project_id,
                        caller=caller,
                        admission=self._model_admission,
                        conversation_id=(
                            self._conversation_id
                            if self._invocation_context is None
                            or self._invocation_context.conversation_id == self._conversation_id
                            else None
                        ),
                    ),
                ):
                    result = await self._tool.execute(tool_input)
                    if evidence is not None:
                        with self._session_factory() as publication:
                            evidence.publish(publication)
                            publication.commit()
                    return result
