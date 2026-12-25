import logging
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool
from sqlmodel import SQLModel

from backend.core.db.migration_timeouts import install_migration_timeouts
from backend.core.db.urls import owner_database_url
from backend.models.access.groups import Group, GroupMember, ProjectGroupMember  # noqa: F401
from backend.models.access.mfa import MfaCredential  # noqa: F401
from backend.models.access.requests import AccessRequest  # noqa: F401
from backend.models.access.sessions import AuthSession  # noqa: F401

# Import all models so SQLModel.metadata picks them up.
from backend.models.access.users import User  # noqa: F401
from backend.models.access.webauthn import WebauthnCredential  # noqa: F401
from backend.models.agent_search_exploration import (  # noqa: F401
    AgentSearchExploration,
)
from backend.models.assets.bookmarks import UserAssetBookmark  # noqa: F401
from backend.models.assets.collections import AssetCollection  # noqa: F401
from backend.models.assets.comments import AssetComment  # noqa: F401
from backend.models.assets.custom_fields import (  # noqa: F401
    AssetCustomFieldSchema,
    AssetCustomFieldValue,
)
from backend.models.assets.edge_corrections import AssetEdgeCorrection  # noqa: F401
from backend.models.assets.edge_type_definitions import AssetEdgeTypeDefinition  # noqa: F401
from backend.models.assets.edges import AssetEdge  # noqa: F401
from backend.models.assets.embed_tokens import AssetEmbedToken  # noqa: F401
from backend.models.assets.external_lineage_events import ExternalLineageEvent  # noqa: F401
from backend.models.assets.glossary_terms import AssetGlossaryTerm  # noqa: F401
from backend.models.assets.graph_executions import AssetGraphExecution  # noqa: F401
from backend.models.assets.health import AssetHealth  # noqa: F401
from backend.models.assets.materialization_policies import (  # noqa: F401
    AssetMaterializationPolicy,
)
from backend.models.assets.materializations import AssetMaterialization  # noqa: F401
from backend.models.assets.notes import AssetNote  # noqa: F401
from backend.models.assets.permissions import AssetPermission  # noqa: F401
from backend.models.assets.provenance_operations import (  # noqa: F401
    AssetUnitProvenance,
    ProvenanceOperation,
)
from backend.models.assets.share_links import AssetShareLink  # noqa: F401
from backend.models.assets.sync_previews import ConnectorSyncPreview  # noqa: F401
from backend.models.assets.tags import AssetTag  # noqa: F401
from backend.models.assets.versions import AssetVersion  # noqa: F401
from backend.models.audit.chain_verifications import AuditChainVerification  # noqa: F401
from backend.models.audit.chain_watermarks import AuditChainWatermark  # noqa: F401
from backend.models.audit.destinations import AuditDestination  # noqa: F401
from backend.models.audit.logs import AuditLog  # noqa: F401
from backend.models.automation import (  # noqa: F401
    AgentProjectAsset,
    Function,
    FunctionPackageAccessRequest,
    FunctionRunManifest,
    WorkflowAgentTask,
    WorkflowAgentTaskRunManifest,
)
from backend.models.communications.alert_channels import AlertChannel, AlertDelivery  # noqa: F401
from backend.models.communications.broadcast_messages import BroadcastMessage  # noqa: F401
from backend.models.communications.conversations import (  # noqa: F401
    Conversation,
    ConversationWorkspaceTab,
    Message,
)
from backend.models.communications.email_digest_prefs import EmailDigestPref  # noqa: F401
from backend.models.communications.notification_subscriptions import (
    NotificationSubscription,  # noqa: F401
)
from backend.models.communications.notifications import Notification  # noqa: F401
from backend.models.communications.realtime_connections import RealtimeConnection  # noqa: F401
from backend.models.connectors.accounts import ConnectorAccount  # noqa: F401
from backend.models.connectors.configs import ConnectorConfig  # noqa: F401
from backend.models.connectors.dynamic_partition_keys import DynamicPartitionKey  # noqa: F401
from backend.models.connectors.ingestion_jobs import IngestionJob  # noqa: F401
from backend.models.connectors.oauth_apps import PlatformOAuthApp  # noqa: F401
from backend.models.connectors.sms_opt_outs import SmsOptOut  # noqa: F401
from backend.models.connectors.stream_states import ConnectorStreamState  # noqa: F401
from backend.models.connectors.webhook_events import ConnectorWebhookEvent  # noqa: F401
from backend.models.connectors.writeback_receipts import ConnectorWritebackReceipt  # noqa: F401
from backend.models.documents.collab_documents import CollabDocument  # noqa: F401
from backend.models.documents.consents import DocumentConsent  # noqa: F401
from backend.models.documents.documents import (  # noqa: F401
    Document,
    DocumentChunk,
    DocumentElement,
)
from backend.models.documents.reports import Report  # noqa: F401
from backend.models.documents.workspace_attachments import DocumentWorkspaceAttachment  # noqa: F401
from backend.models.documents.workspaces import DocumentWorkspace  # noqa: F401
from backend.models.events.domain_events import DomainEvent  # noqa: F401
from backend.models.file_asset import FileAsset  # noqa: F401
from backend.models.file_upload_sessions import FileUploadSession  # noqa: F401
from backend.models.function_previews import FunctionPreviewRun  # noqa: F401
from backend.models.knowledge.entities import (  # noqa: F401
    Entity,
    EntityRelationship,
    OntologySchema,
)
from backend.models.knowledge.entity_document_contributions import (  # noqa: F401
    EntityDocumentContribution,
)
from backend.models.knowledge.entity_embeddings import EntityEmbedding  # noqa: F401
from backend.models.knowledge.entity_geo_positions import EntityGeoPosition  # noqa: F401
from backend.models.knowledge.entity_profiles import EntityProfile  # noqa: F401
from backend.models.knowledge.entity_resolution_decisions import (  # noqa: F401
    EntityMergeHistory,
    EntityResolutionDecision,
)
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition  # noqa: F401
from backend.models.knowledge.geo_raster_overlays import GeoRasterOverlay  # noqa: F401
from backend.models.knowledge.geo_space_time_searches import GeoSpaceTimeSearchRun  # noqa: F401
from backend.models.knowledge.glossary_terms import GlossaryTerm  # noqa: F401
from backend.models.knowledge.identity_resolution import (  # noqa: F401
    EntityGraphRevision,
    EntityGraphRevisionElection,
    EntityGraphRevisionMembership,
    EntityIdentifierClaim,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
    IdentityNamespace,
)
from backend.models.knowledge.ontology_entity_contributions import (  # noqa: F401
    OntologyEntityContribution,
)
from backend.models.knowledge.ontology_extraction_batches import (  # noqa: F401
    OntologyExtractionBatch,
    OntologyExtractionBatchDocument,
)
from backend.models.knowledge.ontology_extraction_reviews import (  # noqa: F401
    OntologyExtractionReview,
)
from backend.models.knowledge.ontology_graph_fact_proposals import (  # noqa: F401
    OntologyGraphFactProposal,
)
from backend.models.knowledge.ontology_projection_policies import (
    OntologyProjectionPolicy,  # noqa: F401
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun  # noqa: F401
from backend.models.knowledge.ontology_property_provenance import (  # noqa: F401
    OntologyPropertyProvenance,
)
from backend.models.knowledge.ontology_relationship_contributions import (  # noqa: F401
    OntologyRelationshipContribution,
)
from backend.models.knowledge.ontology_snapshots import OntologySnapshot  # noqa: F401
from backend.models.knowledge.operation_progress import OperationProgress  # noqa: F401
from backend.models.knowledge.relationship_type_definitions import (  # noqa: F401
    RelationshipTypeDefinition,
)
from backend.models.knowledge.site_models import SiteModelVersion  # noqa: F401
from backend.models.knowledge.spatial_coverage import SpatialCoverageEvidence  # noqa: F401
from backend.models.knowledge.spatial_transform_reviews import (  # noqa: F401
    SpatialFrameTransformReview,
)
from backend.models.knowledge.term_relationships import TermRelationship  # noqa: F401
from backend.models.operations.backup_runs import BackupRun  # noqa: F401
from backend.models.operations.backup_schedules import BackupScheduleConfig  # noqa: F401
from backend.models.operations.health_compute_runs import (  # noqa: F401
    HealthComputeBatch,
    HealthComputeRun,
)
from backend.models.operations.object_storage_restore_drills import (
    ObjectStorageRestoreDrill,  # noqa: F401
)
from backend.models.operations.pitr_restore_drills import PitrRestoreDrill  # noqa: F401
from backend.models.operations.quality_runs import QualityRun  # noqa: F401
from backend.models.operations.scheduled_task_states import ScheduledTaskState  # noqa: F401
from backend.models.operations.synthetic_probe_results import SyntheticProbeResult  # noqa: F401
from backend.models.operations.walg_base_backups import WalgBaseBackup  # noqa: F401
from backend.models.pipelines import (  # noqa: F401
    ManagedPipelineBackfill,
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionVersion,
    ManagedPipelineNode,
    ManagedPipelineRun,
    ManagedPipelineRunNode,
    ManagedPipelineTrigger,
)
from backend.models.pipelines.llm_models import LLMModel  # noqa: F401
from backend.models.pipelines.pipeline_run_outputs import PipelineRunOutput  # noqa: F401
from backend.models.pipelines.pipeline_runs import PipelineAuditEntry, PipelineRun  # noqa: F401
from backend.models.pipelines.provider_caches import ManagedProviderCache  # noqa: F401
from backend.models.pipelines.provider_evidence import ManagedProviderEvidence  # noqa: F401
from backend.models.project_branches import (  # noqa: F401
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
    ProjectBranchMergeRun,
)
from backend.models.project_main_members import (  # noqa: F401
    ProjectMainCompactionCursor,
    ProjectMainCompactionRun,
    ProjectMainMember,
)
from backend.models.projects.asset_pins import ProjectAssetPin  # noqa: F401
from backend.models.projects.members import ProjectMember  # noqa: F401
from backend.models.projects.projects import Project  # noqa: F401
from backend.models.publishing import PublishedDataset  # noqa: F401
from backend.models.search.queries import SearchQuery  # noqa: F401
from backend.models.search.saved_searches import SavedSearch  # noqa: F401
from backend.models.tables.branches import DataTableBranch  # noqa: F401
from backend.models.tables.checkouts import DataTableCheckout  # noqa: F401
from backend.models.tables.data_quality_rules import DataQualityRule  # noqa: F401
from backend.models.tables.data_tables import DataTable  # noqa: F401
from backend.models.tables.files import (  # noqa: F401
    DataTableFile,
    DataTableStats,
)
from backend.models.tables.identity_files import (  # noqa: F401
    DataTableIdentityFileIndex,
    DataTableIdentityFilePosition,
)
from backend.models.tables.schema_snapshots import DataTableSchemaSnapshot  # noqa: F401
from backend.models.tables.source_writebacks import SourceWriteback  # noqa: F401
from backend.models.tables.spreadsheets import SpreadsheetWorkspace  # noqa: F401
from backend.models.tables.tabular_ontology import (  # noqa: F401
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
    TabularOntologyProfile,
    TabularOntologyProposal,
)
from backend.models.tables.tabular_ontology_purge import (  # noqa: F401
    TabularOntologyMappingPurgeRun,
)
from backend.models.tables.tabular_property_index import (  # noqa: F401
    TabularOntologyPropertyIndexRun,
)
from backend.models.tables.transactions import DataTableTransaction  # noqa: F401
from backend.models.tenants.secrets import TenantSecret  # noqa: F401
from backend.models.tenants.share_agreements import TenantShareAgreement  # noqa: F401
from backend.models.tenants.system_settings import SystemSetting  # noqa: F401
from backend.models.tenants.tenants import Tenant  # noqa: F401
from backend.models.usage.admissions import UsageAdmission  # noqa: F401
from backend.models.usage.events import UsageEvent  # noqa: F401
from backend.models.usage.token_usage import TokenUsage  # noqa: F401
from backend.models.video import VideoAsset, VideoWorkspace  # noqa: F401
from backend.models.web_corpus import (  # noqa: F401
    WebCorpus,
    WebCorpusClassification,
    WebCorpusDataTable,
    WebCorpusDocument,
    WebCorpusSeed,
    WebCrawlFetch,
    WebCrawlHostPolicy,
    WebCrawlLink,
    WebCrawlRun,
    WebCrawlUrl,
)
from backend.models.web_corpus.campaigns import WebCorpusCampaignProfile  # noqa: F401
from backend.models.workspaces.network import NetworkWorkspace  # noqa: F401
from backend.models.workspaces.network_entities import NetworkWorkspaceEntity  # noqa: F401
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection  # noqa: F401
from backend.models.workspaces.network_mappings import NetworkMapping  # noqa: F401
from backend.models.workspaces.ontology import OntologyWorkspace  # noqa: F401
from backend.models.workspaces.ontology_studio_views import OntologyStudioView  # noqa: F401
from backend.models.workspaces.snapshots import WorkspaceSnapshot  # noqa: F401
from backend.models.workspaces.thumbnails import WorkspaceThumbnail  # noqa: F401

config = context.config

# Only configure logging from alembic.ini when running `alembic upgrade`
# from the CLI (no root handlers installed yet). When embedded in the
# api via `backend.main::_run_migrations`, the app's configure_logging()
# has already installed the text/JSON formatter + correlation-ID filter
# on the root logger, and calling fileConfig here would (a) disable every
# existing logger via its default `disable_existing_loggers=True` and
# (b) replace our handler with alembic.ini's plain console handler,
# silencing all app logs for the rest of the process lifetime.
if config.config_file_name is not None and not logging.getLogger().handlers:
    fileConfig(config.config_file_name)

target_metadata = SQLModel.metadata

# Override the sqlalchemy.url from alembic.ini with the runtime value.
sync_url = owner_database_url()
config.set_main_option("sqlalchemy.url", sync_url)


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    Configures the context with just a URL and not an Engine. Calls to
    context.execute() here emit the given string to the script output.

    No timeout guard here: offline mode emits SQL for an operator to run in a session we
    do not own, and the guard is per statement (CONCURRENTLY DDL has to be exempt), which
    a static script cannot express. Every path that actually connects -- the CLI, the API
    startup upgrade, the rehearsal script -- goes through run_migrations_online.
    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    Creates an Engine and associates a connection with the context.
    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    # Installed before the first statement goes out. An unbounded DDL that queues behind
    # an open transaction parks every reader that arrives after it, which is how one
    # ALTER TABLE stopped the API answering (see backend/core/db/migration_timeouts.py).
    install_migration_timeouts(connectable)

    with connectable.connect() as connection:
        # One transaction per migration: a lock one migration takes is released
        # before the next one starts waiting for its own.
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            transaction_per_migration=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
