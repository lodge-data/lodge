"""Apps published to anonymous visitors, and the immutable bundles they serve.

A publication is a revocable capability: whoever holds its link may open the
app and read, as a viewer with no clearances, the project it was published
from. The link is never stored. The row keeps a random nonce, and the link is
an HMAC of the publication id and that nonce under the deployment secret, so a
read of this table cannot recover a link while a publisher can be shown theirs
again. Lookups go through the SHA-256 of the link, as embed tokens do.

A bundle is the compiled app, stored once per content hash and bound to the
publication, app workspace, revision, project and tenant it was published
from. Republishing points the publication at a new bundle; the earlier bundles
stay readable through the same publication so a visitor mid-load does not
break, and every one of them stops being served when the publication is
revoked.

Publications are Main-only control plane, like embed tokens: a public app
serves the project's Main data.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class PublicAppPublication(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One app workspace published to anyone holding its link."""

    __tablename__ = "public_app_publications"
    __branch_main_only__ = True
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_public_app_publications_token_hash"),
        # One live publication per app: republishing updates it in place.
        Index(
            "uq_public_app_publications_live_workspace",
            "app_workspace_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
        # One live publication per self-serve subdomain slug across the installation.
        Index(
            "uq_public_app_publications_live_subdomain_slug",
            "subdomain_slug",
            unique=True,
            postgresql_where=text("revoked_at IS NULL AND subdomain_slug IS NOT NULL"),
        ),
        CheckConstraint("revision >= 1", name="ck_public_app_publications_revision"),
        CheckConstraint(
            "length(bundle_sha256) = 64", name="ck_public_app_publications_bundle_sha256"
        ),
        CheckConstraint(
            "subdomain_slug IS NULL OR subdomain_slug ~ '^[a-z0-9][a-z0-9-]{0,61}[a-z0-9]$'",
            name="ck_public_app_publications_subdomain_slug",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    app_workspace_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("app_workspaces.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    #: SHA-256 hex digest of the link token.
    token_hash: str = Field(max_length=64, sa_column_kwargs={"nullable": False})
    #: Random input the link token is derived from; never the token itself.
    token_nonce: str = Field(max_length=64, sa_column_kwargs={"nullable": False})
    display_name: str = Field(max_length=512, sa_column_kwargs={"nullable": False})
    #: Optional self-serve subdomain label under ``LODGE_PUBLIC_APP_SUBDOMAIN_BASE``.
    subdomain_slug: Optional[str] = Field(
        default=None, max_length=63, sa_column_kwargs={"nullable": True}
    )
    #: The app workspace revision the current bundle was compiled from.
    revision: int = Field(sa_column=Column(Integer, nullable=False))
    bundle_sha256: str = Field(max_length=64, sa_column_kwargs={"nullable": False})
    css: str = Field(
        default="",
        sa_column=Column(Text, nullable=False, server_default=""),
    )
    theme: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    )
    #: Declared tile audiences from the app's ``lodge.app.json`` at the published
    #: revision: ``{tile id: [audience keys]}`` (``modules.public_apps.tiles``).
    tiles: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    )
    #: The entity types an open link's visitors are answered for, worked out from the
    #: app when it was published (``modules.public_apps.read_types``). Null: every type.
    read_entity_types: Optional[list[str]] = Field(
        default=None, sa_column=Column(JSONB(none_as_null=True), nullable=True)
    )
    published_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    published_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    )
    revoked_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    revoked_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )


class PublicAppBundle(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """The compiled, self-contained JavaScript of one published app revision."""

    __tablename__ = "public_app_bundles"
    __branch_main_only__ = True
    __table_args__ = (
        UniqueConstraint("publication_id", "sha256", name="uq_public_app_bundles_publication_sha"),
        CheckConstraint("length(sha256) = 64", name="ck_public_app_bundles_sha256"),
        CheckConstraint("byte_size > 0", name="ck_public_app_bundles_byte_size"),
    )

    publication_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("public_app_publications.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    app_workspace_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("app_workspaces.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    revision: int = Field(sa_column=Column(Integer, nullable=False))
    #: SHA-256 hex digest of the uncompressed JavaScript.
    sha256: str = Field(max_length=64, sa_column_kwargs={"nullable": False})
    #: Size of the uncompressed JavaScript.
    byte_size: int = Field(sa_column=Column(Integer, nullable=False))
    #: The JavaScript, gzip-compressed once at publish time.
    gzip_body: bytes = Field(sa_column=Column(LargeBinary, nullable=False))
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )


__all__ = ["PublicAppBundle", "PublicAppPublication"]
