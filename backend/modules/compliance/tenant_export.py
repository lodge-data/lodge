"""Tenant-level data portability export.

Assembles a machine-readable bundle of all data scoped to a given
``tenant_id``.  Mirrors the manifest-driven design of
:mod:`backend.modules.compliance.user_export` but scoped to the
tenant_id column present on most asset tables.

Design notes:

- **NULL-tenant handling.**  All tenant_ids are NULL until
  multi-tenancy is activated and tenant_ids are backfilled.
  A ``tenant_id=None`` call exports rows where ``tenant_id IS NULL``.
  Once multi-tenancy is active, exports scope to the specific
  tenant's rows only.

- **Secrets excluded.**  ``TenantSecret.ciphertext`` is never
  included; the bundle is for data portability, not credential
  migration.  ``TenantSecret`` rows *are* exported (``key``, timestamps,
  etc.) so operators can reconstruct which secrets need re-configuration
  on the new deployment.  ``ApiKey.key_hash`` is similarly excluded.

- **Per-table cap.**  A configurable ``max_rows_per_table`` prevents
  runaway memory on large tenants.  Capped sections surface a
  ``truncated=True`` flag.

- **Audit-after-build.**  The endpoint emits a ``admin.tenant.export``
  audit event after the bundle is assembled successfully so a failed
  export is never recorded as "done".
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from sqlmodel import Session, select

from backend.models.access.api_keys import ApiKey
from backend.models.access.groups import Group
from backend.models.access.service_accounts import ServiceAccount
from backend.models.assets.custom_fields import AssetCustomFieldSchema
from backend.models.assets.edges import AssetEdge
from backend.models.assets.embed_telemetry import PublicEmbedTelemetry
from backend.models.assets.glossary_terms import AssetGlossaryTerm
from backend.models.assets.health import AssetHealth
from backend.models.assets.materializations import AssetMaterialization
from backend.models.assets.permissions import AssetPermission
from backend.models.assets.tags import AssetTag
from backend.models.communications.alert_channels import AlertChannel
from backend.models.communications.webhook_subscriptions import WebhookSubscription
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import (
    EntityMergeHistory,
    EntityResolutionDecision,
)
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityGraphRevisionElection,
    EntityGraphRevisionMembership,
    EntityIdentifierClaim,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
    IdentityNamespace,
)
from backend.models.knowledge.ontology_snapshots import OntologySnapshot
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.operations.quality_runs import QualityRun
from backend.models.operations.retention_policies import RetentionPolicy
from backend.models.projects.projects import Project
from backend.models.search.clicks import SearchClickEvent
from backend.models.search.queries import SearchQuery
from backend.models.search.saved_searches import SavedSearch
from backend.models.tables.data_quality_rules import DataQualityRule
from backend.models.tables.data_tables import DataTable
from backend.models.tables.schema_snapshots import DataTableSchemaSnapshot
from backend.models.tenants.custom_domains import TenantCustomDomain
from backend.models.tenants.quotas import TenantQuota
from backend.models.tenants.secrets import TenantSecret
from backend.models.tenants.tenants import Tenant
from backend.models.usage.events import UsageEvent

# Reuse serialization helpers from the user export module.
from backend.modules.compliance.user_export import ExportSpec, _row_to_dict

logger = logging.getLogger(__name__)

DEFAULT_MAX_ROWS_PER_TABLE = 50_000

# Bump when the manifest changes shape meaningfully.
_MANIFEST_VERSION = 1


# ---------------------------------------------------------------------------
# Tenant-scoped manifest
# ---------------------------------------------------------------------------

TENANT_EXPORT_MANIFEST: tuple[ExportSpec, ...] = (
    # Core tenant identity
    ExportSpec(
        model=Tenant,
        column="id",
        label="tenant",
        # A restored organization must never inherit the originating billing account.
        exclude=frozenset(
            {
                "card_fingerprint",
                "stripe_customer_id",
                "stripe_subscription_id",
                "marketplace",
                "month_to_date_microusd",
                "month_to_date_at",
                "spend_cap_usd",
                "plan",
                "billing_interval",
                "current_period_end",
                "cancel_at_period_end",
                "canceled_at",
                "billing_state",
                "trial_ends_at",
                "billing_state_changed_at",
                # Nor a pending deletion: a restore must not be purged a minute later.
                "purge_requested_at",
                "purge_claimed_at",
            }
        ),
    ),
    ExportSpec(model=TenantCustomDomain, column="tenant_id", label="custom_domains"),
    ExportSpec(model=TenantQuota, column="tenant_id", label="quotas"),
    # Projects + assets
    ExportSpec(model=Project, column="tenant_id", label="projects"),
    ExportSpec(model=Document, column="tenant_id", label="documents"),
    ExportSpec(model=DataTable, column="tenant_id", label="datatables"),
    ExportSpec(model=Entity, column="tenant_id", label="entities"),
    ExportSpec(model=EntityRelationship, column="tenant_id", label="entity_relationships"),
    # Ontology
    ExportSpec(model=EntityTypeDefinition, column="tenant_id", label="entity_type_definitions"),
    ExportSpec(
        model=RelationshipTypeDefinition,
        column="tenant_id",
        label="relationship_type_definitions",
    ),
    ExportSpec(model=IdentityNamespace, column="tenant_id", label="identity_namespaces"),
    ExportSpec(
        model=EntityIdentifierClaim,
        column="tenant_id",
        label="entity_identifier_claims",
    ),
    ExportSpec(
        model=EntityResolutionContract,
        column="tenant_id",
        label="entity_resolution_contracts",
    ),
    ExportSpec(model=EntityResolutionRun, column="tenant_id", label="entity_resolution_runs"),
    ExportSpec(
        model=EntityResolutionCandidate,
        column="tenant_id",
        label="entity_resolution_candidates",
    ),
    ExportSpec(
        model=EntityResolutionDecision,
        column="tenant_id",
        label="entity_resolution_decisions",
    ),
    ExportSpec(model=EntityMergeHistory, column="tenant_id", label="entity_merge_history"),
    ExportSpec(model=EntityGraphRevision, column="tenant_id", label="entity_graph_revisions"),
    ExportSpec(
        model=EntityGraphRevisionMembership,
        column="tenant_id",
        label="entity_graph_revision_memberships",
    ),
    ExportSpec(
        model=EntityGraphRevisionElection,
        column="tenant_id",
        label="entity_graph_revision_elections",
    ),
    ExportSpec(model=OntologySnapshot, column="tenant_id", label="ontology_snapshots"),
    # Organization primitives
    ExportSpec(model=AssetTag, column="tenant_id", label="asset_tags"),
    ExportSpec(model=AssetEdge, column="tenant_id", label="asset_edges"),
    ExportSpec(model=AssetMaterialization, column="tenant_id", label="asset_materializations"),
    ExportSpec(model=AssetHealth, column="tenant_id", label="asset_health"),
    ExportSpec(model=AssetPermission, column="tenant_id", label="asset_permissions"),
    ExportSpec(model=AssetCustomFieldSchema, column="tenant_id", label="custom_field_schemas"),
    ExportSpec(model=AssetGlossaryTerm, column="tenant_id", label="asset_glossary_terms"),
    # Glossary + quality
    ExportSpec(model=GlossaryTerm, column="tenant_id", label="glossary_terms"),
    ExportSpec(model=DataQualityRule, column="tenant_id", label="data_quality_rules"),
    ExportSpec(model=DataTableSchemaSnapshot, column="tenant_id", label="schema_snapshots"),
    ExportSpec(model=QualityRun, column="tenant_id", label="quality_runs"),
    # Groups + access
    ExportSpec(model=Group, column="tenant_id", label="groups"),
    # Integrations
    ExportSpec(
        model=WebhookSubscription,
        column="tenant_id",
        label="webhook_subscriptions",
        exclude=frozenset({"secret"}),
    ),
    ExportSpec(
        model=AlertChannel,
        column="tenant_id",
        label="alert_channels",
        exclude=frozenset({"auth_token_encrypted"}),
    ),
    ExportSpec(model=ServiceAccount, column="tenant_id", label="service_accounts"),
    # API keys — key_hash excluded (SHA-256 of a 256-bit secret; still
    # a credential artifact that allows offline brute-force correlation).
    # key_prefix, rate_limit_per_minute, revoked_at are portability data.
    ExportSpec(
        model=ApiKey,
        column="tenant_id",
        label="api_keys",
        exclude=frozenset({"key_hash"}),
    ),
    # Tenant secrets — ciphertext excluded; operators must re-configure
    # credentials on the new deployment. key, description, timestamps
    # are portability data so the operator knows what to re-configure.
    ExportSpec(
        model=TenantSecret,
        column="tenant_id",
        label="tenant_secrets",
        exclude=frozenset({"ciphertext"}),
    ),
    # Saved searches + analytics
    ExportSpec(model=SavedSearch, column="tenant_id", label="saved_searches"),
    ExportSpec(model=SearchQuery, column="tenant_id", label="search_queries"),
    ExportSpec(model=SearchClickEvent, column="tenant_id", label="search_clicks"),
    ExportSpec(
        model=PublicEmbedTelemetry,
        column="tenant_id",
        label="public_embed_telemetry",
    ),
    # Lifecycle + metering
    ExportSpec(model=RetentionPolicy, column="tenant_id", label="retention_policies"),
    ExportSpec(model=UsageEvent, column="tenant_id", label="usage_events"),
)


# ---------------------------------------------------------------------------
# Null-tenant query helper
# ---------------------------------------------------------------------------


def _query_tenant_section(
    session: Session,
    spec: ExportSpec,
    tenant_id: Optional[uuid.UUID],
    max_rows: int,
) -> dict[str, Any]:
    """Run one manifest entry scoped to ``tenant_id`` (or IS NULL).

    When ``tenant_id`` is None, uses ``column IS NULL`` so legacy
    null-tenant rows are included.  When not None, uses an equality
    predicate so only that tenant's rows are returned.

    No ``custom_query`` support — all tenant manifest entries use
    the standard single-column filter.
    """
    column_attr = getattr(spec.model, spec.column, None)
    if column_attr is None:
        logger.warning(
            "tenant export manifest entry references missing column %s.%s",
            spec.model.__name__,
            spec.column,
        )
        return {"rows": [], "count": 0, "truncated": False}

    if tenant_id is None:
        predicate = column_attr.is_(None)
    else:
        predicate = column_attr == tenant_id

    stmt = select(spec.model).where(predicate).limit(max_rows + 1)
    rows = list(session.scalars(stmt).all())
    truncated = len(rows) > max_rows
    if truncated:
        rows = rows[:max_rows]
    return {
        "rows": [_row_to_dict(r, spec.exclude) for r in rows],
        "count": len(rows),
        "truncated": truncated,
    }


# ---------------------------------------------------------------------------
# Bundle + main entry point
# ---------------------------------------------------------------------------


@dataclass
class TenantExportBundle:
    """The assembled tenant-level portability bundle.

    ``sections`` maps each manifest label to a dict with:
      - ``rows``: list of per-row dicts
      - ``count``: int, rows returned (after cap)
      - ``truncated``: bool, True iff the cap was hit

    ``manifest_version`` is bumped when a spec is added/removed.
    """

    tenant_id: Optional[uuid.UUID]
    exported_at: str
    manifest_version: int
    sections: dict[str, dict[str, Any]] = field(default_factory=dict)
    truncated_any: bool = False


def build_tenant_export(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    max_rows_per_table: int = DEFAULT_MAX_ROWS_PER_TABLE,
    manifest: Optional[Iterable[ExportSpec]] = None,
) -> TenantExportBundle:
    """Assemble the full portability bundle for ``tenant_id``.

    Pass ``tenant_id=None`` to export the legacy single-tenant
    deployment (all rows where ``tenant_id IS NULL``).

    The caller is responsible for authorization gating; this helper
    has no opinion on who can run it.
    """
    used_manifest = tuple(manifest) if manifest is not None else TENANT_EXPORT_MANIFEST
    sections: dict[str, dict[str, Any]] = {}
    truncated_any = False

    for spec in used_manifest:
        if spec.label in sections:
            raise ValueError(f"duplicate export label {spec.label!r} in manifest")
        section = _query_tenant_section(session, spec, tenant_id, max_rows_per_table)
        if section["truncated"]:
            truncated_any = True
        sections[spec.label] = section

    return TenantExportBundle(
        tenant_id=tenant_id,
        exported_at=datetime.now(timezone.utc).isoformat(),
        manifest_version=_MANIFEST_VERSION,
        sections=sections,
        truncated_any=truncated_any,
    )
