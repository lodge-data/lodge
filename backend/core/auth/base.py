import uuid
from abc import ABC, abstractmethod
from typing import Literal, Optional

from pydantic import BaseModel, Field


class AuthToken(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class AuthUser(BaseModel):
    """The resolved caller identity for an authenticated request.

    ``principal_kind`` distinguishes human users (the default,
    matches every historical use) from service accounts (machine
    identities) and from the anonymous visitors of a published app
    (``public_app``) and guests (``guest``), built only by ``viewer_principal``.
    Callers that persist ``email`` / treat
    the identity as a real mailbox MUST gate on
    ``principal_kind == "user"`` — the synthetic email on a
    service-account AuthUser is clearly non-deliverable, but
    writing it to a grant/audit row would still corrupt the
    record with a non-real address.

    ``tenant_id`` is the principal's active tenant. Stays
    ``None`` until tenants are activated for a deployment so
    callers on a deployment without tenants enabled continue to
    see a single shared scope.
    """

    user_id: str
    email: str
    display_name: str
    is_admin: bool = False
    principal_kind: Literal["user", "service_account", "public_app", "guest"] = "user"
    tenant_id: Optional[uuid.UUID] = None
    organizations: dict[uuid.UUID, str] = Field(default_factory=dict)
    organization_origin: str | None = None
    # A verified Lodge user reading through a public app keeps their data
    # principal, but the app may use only the publication's read surface.
    public_app_viewer: bool = Field(default=False, exclude=True)
    force_password_change: bool = False
    # Scopes granted to the calling principal. ``None`` is
    # the unrestricted-access path (cookie/JWT users acting in their
    # own browser session); a list (possibly empty) means the
    # caller authenticated via an API key or service account and
    # the runtime gate enforces the matrix at endpoint level.
    granted_scopes: Optional[list[str]] = None
    # The key's project allowlist; ``None`` is unrestricted. See
    # ``ApiKey.project_ids`` for the NULL-vs-empty semantics.
    granted_project_ids: Optional[list[uuid.UUID]] = None
    # ``users.is_admin`` of a project-scoped key's owner. ``is_admin`` above is
    # suppressed for such a key; this keeps the owner's authority available to
    # ``require_project_confined_tenant_capability`` and, for a trusted delegate
    # principal only, the project resolver. Excluded from serialization: it is an
    # authorization input, not caller identity.
    key_owner_is_admin: bool = Field(default=False, exclude=True)
    # Organization an untenanted owner's API key acts in when the request names
    # none. The web app names one on every request; a key or MCP client cannot be
    # expected to. Scope only, never authority: ``tenant_id`` stays ``None``.
    key_default_tenant_id: Optional[uuid.UUID] = Field(default=None, exclude=True)
    # Set only by the trusted ``project_user_principal`` factory. Inside
    # ``granted_project_ids`` the project resolver answers as the underlying user
    # -- their real admin flag and tenant-wide project grants -- so the delegate
    # keeps exactly the actor's authority in the selected project. Outside the
    # allowlist it reaches nothing, and every check that reads ``is_admin`` or
    # tenant capabilities directly sees a project-scoped, non-admin principal.
    delegated_project_authority: bool = Field(default=False, exclude=True)
    # The api_keys.id that authenticated this request, or None for a
    # browser session. Audit records name the key, not only the user behind it.
    api_key_id: Optional[uuid.UUID] = Field(default=None, exclude=True)
    # That key's name, captured at authentication. The api_keys table is
    # row-secured from request sessions, so a later lookup by id finds nothing.
    api_key_name: Optional[str] = Field(default=None, exclude=True)
    # Set only by the view-as factory for a hypothetical member: inside
    # ``granted_project_ids`` the project resolver answers from this role and
    # these groups alone, since the person has no membership rows of their own.
    view_as_role_id: Optional[uuid.UUID] = Field(default=None, exclude=True)
    view_as_group_ids: tuple[uuid.UUID, ...] = Field(default=(), exclude=True)
    # Set only by the view-as factory for a real person: ``user_id`` is then the
    # session's id, so nothing keyed by a user (their chats, notifications, My
    # files) is found, and the project resolver answers as this person.
    view_as_user_id: Optional[str] = Field(default=None, exclude=True)
    # Set only by the viewer-principal factories: the publication this principal
    # reads through. ``granted_project_ids`` then holds the publication's project
    # first and its approved source projects after it, and the database
    # principal names the publication so row security admits the same sources.
    viewer_publication_id: Optional[uuid.UUID] = Field(default=None, exclude=True)


class AuthProvider(ABC):
    @abstractmethod
    async def authenticate(self, credential: str, secret: str) -> Optional[AuthToken]:
        """Authenticate a user with the given credential (email) and secret (password).
        Returns an AuthToken on success or None on failure."""
        ...

    @abstractmethod
    async def validate_access_token(self, token: str) -> Optional[AuthUser]:
        """Validate an access token and return the associated user, or None if invalid."""
        ...

    @abstractmethod
    async def refresh(self, refresh_token: str) -> Optional[AuthToken]:
        """Exchange a valid refresh token for a new token pair.
        Returns None if the refresh token is invalid or expired."""
        ...

    @abstractmethod
    async def revoke(self, token: str) -> bool:
        """Revoke a token (access or refresh). Returns True if revocation succeeded."""
        ...
