"""Authoritative registry for persisted domain-event verbs."""

# ruff: noqa: E501

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class DomainEventSpec:
    verb: str
    label: str
    description: str
    category: str
    webhook_visible: bool = False
    deprecated: bool = False
    canonical_verb: str | None = None
    requires_asset: bool = False
    requires_project: bool = False


@dataclass(frozen=True)
class DomainEventPatternSuggestion:
    value: str
    label: str
    description: str


type _EventRow = tuple[str, str, str, str, str, str | None]


def _row(
    verb: str,
    label: str,
    description: str,
    category: str,
    flags: str = "",
    canonical: str | None = None,
) -> _EventRow:
    """Return one compact event row.

    Flags: ``w`` webhook-visible, ``d`` deprecated, ``a`` requires asset,
    ``p`` requires project.
    """
    return (verb, label, description, category, flags, canonical)


_EVENT_ROWS: tuple[_EventRow, ...] = (
    _row(
        "connector.account.created",
        "Connector account created",
        "An owner selected access for a connected account.",
        "connector",
        "p",
    ),
    _row(
        "connector.login.requested",
        "Sign-in requested",
        "Someone asked a teammate to put sources on the teammate's own login.",
        "connector",
        "p",
    ),
    _row(
        "connector.login.request_resolved",
        "Sign-in request answered",
        "A teammate switched a source to their login, or declined to.",
        "connector",
        "p",
    ),
    _row(
        "access.check_failed",
        "Persona check failed",
        "A persona broke an expectation, or opens records nobody approved it opening.",
        "access",
        "p",
    ),
    _row("asset.created", "Asset created", "A registry-backed asset was created.", "asset", "wa"),
    _row(
        "asset.branch_merged",
        "Asset branch merged",
        "A committed branch asset became part of Main.",
        "asset",
        "a",
    ),
    _row("asset.renamed", "Asset renamed", "An asset display name changed.", "asset", "wa"),
    _row("asset.archive", "Asset archived", "An asset was archived.", "asset", "wa"),
    _row(
        "asset.archived",
        "Asset archived legacy",
        "Legacy archived asset event.",
        "asset",
        "wd",
        "asset.archive",
    ),
    _row("asset.restore", "Asset restored", "An archived asset was restored.", "asset", "wa"),
    _row(
        "asset.restored",
        "Asset restored legacy",
        "Legacy restored asset event.",
        "asset",
        "wd",
        "asset.restore",
    ),
    _row("asset.delete", "Asset deleted", "An asset was deleted.", "asset", "wa"),
    _row(
        "asset.storage_cleanup.cancel_requested",
        "Storage cleanup cancellation requested",
        "The cleanup owner requested cancellation of unused storage removal.",
        "asset",
        "p",
    ),
    _row(
        "asset.storage_cleanup.retried",
        "Storage cleanup retried",
        "The cleanup owner retried unused storage removal.",
        "asset",
        "p",
    ),
    _row(
        "asset.restore_deleted", "Asset undeleted", "A deleted asset was restored.", "asset", "wa"
    ),
    _row(
        "asset.share.granted", "Asset share granted", "An asset share was granted.", "asset", "wa"
    ),
    _row(
        "asset.share.role_changed",
        "Asset share role changed",
        "An asset share role changed.",
        "asset",
        "wa",
    ),
    _row(
        "asset.share.revoked", "Asset share revoked", "An asset share was revoked.", "asset", "wa"
    ),
    _row("asset.tag.added", "Asset tag added", "A tag was added to an asset.", "asset", "wa"),
    _row(
        "asset.tag.label_deleted",
        "Asset tag label deleted",
        "A tag label was deleted.",
        "asset",
        "w",
    ),
    _row(
        "asset.tag.label_recolored",
        "Asset tag label recolored",
        "A tag label color changed.",
        "asset",
        "w",
    ),
    _row("asset.tag.recolored", "Asset tag recolored", "A tag color changed.", "asset", "wa"),
    _row(
        "asset.tag.removed", "Asset tag removed", "A tag was removed from an asset.", "asset", "wa"
    ),
    _row("asset.tag.renamed", "Asset tag renamed", "A tag was renamed.", "asset", "w"),
    _row(
        "datatable.materialized",
        "Data table materialized",
        "A data table was refreshed.",
        "datatable",
        "a",
    ),
    _row(
        "datatable.schema.drift",
        "Data table schema drift",
        "A data table schema changed.",
        "datatable",
        "wa",
    ),
    _row(
        "document.ingested", "Document ingested", "Document ingestion completed.", "document", "wa"
    ),
    _row(
        "document.chunks.materialized",
        "Document chunks materialized",
        "Document chunks refreshed.",
        "document",
        "a",
    ),
    _row(
        "document_workspace.create",
        "Document workspace created legacy",
        "Use asset.created for new creation hooks.",
        "document_workspace",
        "wdap",
        "asset.created",
    ),
    _row(
        "document_workspace.agent_edit",
        "Document workspace edited",
        "An agent edited a document workspace.",
        "document_workspace",
        "wa",
    ),
    _row(
        "document_workspace.agent_checkpoint",
        "Document workspace checkpoint",
        "A document workspace checkpoint was created.",
        "document_workspace",
        "wa",
    ),
    _row(
        "document_workspace.attachment.upload",
        "Document attachment uploaded",
        "A document workspace attachment uploaded.",
        "document_workspace",
        "wa",
    ),
    _row(
        "document_workspace.source_open",
        "Document source opened",
        "A document workspace source was opened.",
        "document_workspace",
        "w",
    ),
    _row(
        "document_workspace.update",
        "Document workspace updated",
        "A document workspace was updated.",
        "document_workspace",
        "wa",
    ),
    _row(
        "network_workspace.update",
        "Network workspace updated",
        "A network workspace view or annotation changed.",
        "network_workspace",
        "a",
    ),
    _row(
        "ontology.field_visit.recorded",
        "Field visit recorded",
        "A representative visit was recorded as account activity.",
        "ontology",
        "wa",
    ),
    _row("entity.deleted", "Entity deleted", "An ontology entity was deleted.", "ontology", "wa"),
    _row(
        "entity.identifier_claim.changed",
        "Identity namespace changed",
        "An identity namespace changed.",
        "ontology",
    ),
    _row(
        "entity.merged",
        "Entity merged",
        "A duplicate record was merged into this one.",
        "ontology",
        "ap",
    ),
    _row(
        "entity.resolution.decision.accepted",
        "Entity resolution accepted",
        "An entity decision was accepted.",
        "ontology",
    ),
    _row(
        "entity.resolution.decision.adjudicated",
        "Entity resolution adjudicated",
        "A proposed entity decision received a reviewed verdict.",
        "ontology",
    ),
    _row(
        "entity.resolution.decision.repaired",
        "Entity resolution repaired",
        "An accepted entity decision was corrected and the graph was rebuilt.",
        "ontology",
    ),
    _row(
        "entity.resolution.decision.repair_restored",
        "Entity resolution repair restored",
        "A corrected entity decision was restored and the graph was rebuilt.",
        "ontology",
    ),
    _row(
        "entity.resolution.decision.cannot_link_overridden",
        "Entity cannot-link overridden",
        "A person merged entities that a human cannot-link kept apart.",
        "ontology",
    ),
    _row(
        "entity.resolution.decision.rejected",
        "Entity resolution rejected",
        "An entity decision was rejected.",
        "ontology",
    ),
    _row(
        "entity.resolution.run.completed",
        "Entity resolution run completed",
        "An entity resolution run reached a completed state.",
        "ontology",
    ),
    _row(
        "entity.resolution.run.failed",
        "Entity resolution run failed",
        "An entity resolution run ended in failure.",
        "ontology",
    ),
    _row(
        "entity.resolution.run.cancelled",
        "Entity resolution run cancelled",
        "An entity resolution run was cancelled.",
        "ontology",
    ),
    _row(
        "managed_pipeline.writeback.review_requested",
        "Writeback review requested",
        "A writeback requested review.",
        "managed_pipeline",
    ),
    _row("model.created", "Model created", "A governed model asset was created.", "model", "wap"),
    _row(
        "model.managed_import.completed",
        "Managed model imported",
        "A verified platform model was registered with a governed release and deployment.",
        "model",
        "wap",
    ),
    _row(
        "model.card.revised",
        "Model card revised",
        "An immutable governed model-card revision was recorded.",
        "model",
        "wap",
    ),
    _row(
        "model.configuration.updated",
        "Model configuration updated",
        "A governed model development or release configuration was revised.",
        "model",
        "wap",
    ),
    _row(
        "model.dataset.linked",
        "Model dataset linked",
        "A table was declared as a training, evaluation, or context dataset of a model.",
        "model",
        "wap",
    ),
    _row(
        "model.dataset.unlinked",
        "Model dataset unlinked",
        "A table was removed from a model's declared datasets.",
        "model",
        "wap",
    ),
    _row(
        "model.runtime_defaults.updated",
        "Model runtime defaults updated",
        "A tenant, project, or model runtime default was changed.",
        "model",
        "wap",
    ),
    _row(
        "model.deployment.queued",
        "Model deployment queued",
        "A released model entered the live deployment queue.",
        "model",
        "wap",
    ),
    _row(
        "model.deployment.failed",
        "Model deployment failed",
        "A live model deployment failed and entered provider cleanup.",
        "model",
        "wap",
    ),
    _row(
        "model.deployment.ready",
        "Model deployment ready",
        "A live model deployment became available at scale zero.",
        "model",
        "wap",
    ),
    _row(
        "model.deployment.stop_requested",
        "Model deployment stop requested",
        "An operator requested removal of a live model deployment.",
        "model",
        "wap",
    ),
    _row(
        "model.deployment.stopped",
        "Model deployment stopped",
        "A live model deployment and its provider resource were removed.",
        "model",
        "wap",
    ),
    _row(
        "model.inference.failed",
        "Model inference failed",
        "A governed live-model inference request failed with complete evidence.",
        "model",
        "wap",
    ),
    _row(
        "model.inference.succeeded",
        "Model inference succeeded",
        "A governed live-model inference request completed.",
        "model",
        "wap",
    ),
    _row(
        "model.run.queued",
        "Model run queued",
        "A governed model run reserved compute and entered the queue.",
        "model",
        "wap",
    ),
    _row(
        "model.run.cancel_requested",
        "Model run cancellation requested",
        "An operator requested cancellation of a model run.",
        "model",
        "wap",
    ),
    _row(
        "model.version.approved",
        "Model version approved",
        "A candidate model version passed governance approval.",
        "model",
        "wap",
    ),
    _row(
        "model.version.registered",
        "Model version registered",
        "A model code bundle was uploaded, built from source, or trained, and registered as a candidate version.",
        "model",
        "wap",
    ),
    _row(
        "model.version.released",
        "Model version released",
        "An approved model version entered a release channel.",
        "model",
        "wap",
    ),
    _row("note.delete", "Note deleted", "A note was deleted.", "note", "wa"),
    _row("note.upsert", "Note upserted", "A note was created or updated.", "note", "wa"),
    _row(
        "ontology.contract_incomplete",
        "Ontology contract incomplete",
        "An ontology contract needs review.",
        "ontology",
    ),
    _row(
        "ontology.object.state_changed",
        "Object state changed",
        "An operational object moved state.",
        "ontology",
        "wap",
    ),
    _row(
        "ontology.object.property_changed",
        "Object property changed",
        "An operational object property changed.",
        "ontology",
        "wap",
    ),
    _row(
        "ontology.operation.succeeded",
        "Operation succeeded",
        "A governed operation executed successfully.",
        "ontology",
        "wap",
    ),
    _row(
        "ontology.operation.failed",
        "Operation failed",
        "A governed operation failed to execute.",
        "ontology",
        "wap",
    ),
    _row(
        "ontology.operation.cancelled",
        "Operation cancelled",
        "A governed operation was cancelled.",
        "ontology",
        "wap",
    ),
    _row(
        "ontology.rule.fired",
        "Operational rule fired",
        "An operational rule claimed an occurrence.",
        "ontology",
        "ap",
    ),
    _row(
        "ontology.entity_graph.revision_activated",
        "Entity graph revision activated",
        "An entity graph revision became active.",
        "ontology",
    ),
    _row(
        "ontology.relationships_blocked",
        "Ontology relationships blocked",
        "Ontology relationships are blocked.",
        "ontology",
    ),
    _row(
        "ontology.resolution_needs_review",
        "Ontology resolution needs review",
        "Ontology resolution needs review.",
        "ontology",
    ),
    _row(
        "ontology.tabular.mapping.approved",
        "Tabular mapping approved",
        "A tabular ontology mapping was approved.",
        "ontology",
    ),
    _row(
        "ontology.tabular.mapping.deactivated_unreadable_source",
        "Tabular source deactivated",
        "A tabular source could not be read.",
        "ontology",
    ),
    _row(
        "ontology.tabular.mapping.automatic_refresh_paused",
        "Tabular mapping auto-refresh paused",
        "An operator paused automatic materialization of a tabular ontology mapping.",
        "ontology",
    ),
    _row(
        "ontology.tabular.mapping.automatic_refresh_resumed",
        "Tabular mapping auto-refresh resumed",
        "An operator resumed automatic materialization of a tabular ontology mapping.",
        "ontology",
    ),
    _row(
        "ontology.tabular.mapping.retired",
        "Tabular mapping retired",
        "A tabular ontology mapping stopped materializing; its outputs remain until purged.",
        "ontology",
    ),
    _row(
        "ontology.tabular.materialized",
        "Tabular ontology materialized",
        "A tabular ontology mapping materialized.",
        "ontology",
    ),
    _row(
        "ontology.tabular.materialization_receipt.corrected",
        "Materialization receipt corrected",
        "A linked correction reconciled a closeout receipt with its completed run and event.",
        "ontology",
        "ap",
    ),
    _row(
        "ontology.observation.identity_corrected",
        "Observation identity corrected",
        "A persisted source observation was reassigned and its ontology projections were rebuilt.",
        "ontology",
        "ap",
    ),
    _row(
        "ontology.spatial.coverage_observed",
        "Spatial coverage observed",
        "New measured explored-space evidence became available.",
        "ontology",
        "ap",
    ),
    _row(
        "ontology.verification.assessed",
        "Engineering verification assessed",
        "A governed requirement-bound verification assessment completed.",
        "ontology",
        "wap",
    ),
    _row(
        "ontology.verification.dispositioned",
        "Engineering verification dispositioned",
        "A human reviewer dispositioned governed verification evidence.",
        "ontology",
        "wap",
    ),
    _row(
        "ontology.verification.refresh_required",
        "Engineering verification refresh required",
        "A governed verification basis changed and requires fresh evidence or review.",
        "ontology",
        "wap",
    ),
    _row(
        "ontology.track.observations_appended",
        "Track observations appended",
        "New positions became available for existing tracked objects.",
        "ontology",
    ),
    _row(
        "ontology.tabular.profiled",
        "Tabular ontology profiled",
        "A tabular ontology source was profiled.",
        "ontology",
    ),
    _row(
        "ontology.tabular.proposed",
        "Tabular ontology proposed",
        "A tabular ontology mapping was proposed.",
        "ontology",
    ),
    _row(
        "ontology.tabular.source.recovered",
        "Tabular source recovered",
        "A tabular source became readable again.",
        "ontology",
    ),
    _row(
        "ontology.document_authority.source_context_mapping_reactivated",
        "Document source-context mapping reactivated",
        "An inactive tabular mapping was reactivated to restore document authority source context.",
        "ontology",
        "ap",
    ),
    _row(
        "agent.input_requested",
        "Agent asked for input",
        "An agent posted a decision card that waits for a person to answer it.",
        "agent",
        "p",
    ),
    _row(
        "agent.input_answered",
        "Agent input answered",
        "A person answered an agent's decision card.",
        "agent",
        "ap",
    ),
    _row(
        "agent.input_dismissed",
        "Agent input dismissed",
        "A person dismissed an agent's decision card without answering it.",
        "agent",
        "ap",
    ),
    _row(
        "ontology.operation.approval_requested",
        "Ontology operation approval requested",
        "A governed ontology operation run is awaiting approval.",
        "ontology",
        "wa",
    ),
    _row(
        "ontology.operation.executed",
        "Ontology operation executed",
        "A governed ontology operation executed.",
        "ontology",
        "wa",
    ),
    _row(
        "project.access_request.approved",
        "Access request approved",
        "A project access request was approved.",
        "project",
        "wp",
    ),
    _row(
        "project.access_request.created",
        "Access request created",
        "A project access request was created.",
        "project",
        "wp",
    ),
    _row(
        "project.access_request.denied",
        "Access request denied",
        "A project access request was denied.",
        "project",
        "wp",
    ),
    _row("project.created", "Project created", "A project was created.", "project", "wp"),
    _row(
        "project.branch.deleted",
        "Project branch deleted",
        "A project branch was recoverably deleted.",
        "project",
        "p",
    ),
    _row(
        "project.branch.restored",
        "Project branch restored",
        "A deleted project branch was restored.",
        "project",
        "p",
    ),
    _row("project.deleted", "Project deleted", "A project was deleted.", "project", "wp"),
    _row(
        "project.member.added",
        "Project member added",
        "A project member was added.",
        "project",
        "wp",
    ),
    _row(
        "project.member.removed",
        "Project member removed",
        "A project member was removed.",
        "project",
        "wp",
    ),
    _row(
        "project.member.role_changed",
        "Project member role changed",
        "A project member role changed.",
        "project",
        "wp",
    ),
    _row("project.renamed", "Project renamed", "A project was renamed.", "project", "wp"),
    _row(
        "publication.doi.minted",
        "Publication DOI minted",
        "A publication DOI was minted.",
        "publication",
        "wa",
    ),
    _row(
        "realtime.connection.disconnect",
        "Realtime disconnected",
        "A realtime connection disconnected.",
        "realtime",
        "a",
    ),
    _row(
        "realtime.connection.join",
        "Realtime joined",
        "A realtime connection joined.",
        "realtime",
        "a",
    ),
    _row(
        "realtime.document.checkpoint",
        "Realtime checkpoint",
        "A realtime checkpoint was created.",
        "realtime",
        "wa",
    ),
    _row(
        "realtime.document.store",
        "Realtime document stored",
        "A realtime document was stored.",
        "realtime",
        "wa",
    ),
    _row(
        "realtime.document.store_failed",
        "Realtime store failed",
        "A realtime document store failed.",
        "realtime",
        "a",
    ),
    _row(
        "realtime.session.create",
        "Realtime session created",
        "A realtime session was created.",
        "realtime",
        "wa",
    ),
    _row("report.created", "Report created", "A report was created.", "report", "wp"),
    _row("report.deleted", "Report deleted", "A report was deleted.", "report", "wp"),
    _row("report.updated", "Report updated", "A report was updated.", "report", "wp"),
    _row("saved_search.alert", "Saved search alert", "A saved search alert fired.", "search", "w"),
    _row("tenant.created", "Tenant created", "A tenant was created.", "tenant", "w"),
    _row("tenant.updated", "Tenant updated", "A tenant was updated.", "tenant", "w"),
    _row("tenant.deleted", "Tenant deleted", "A tenant was soft-deleted.", "tenant"),
    _row("tenant.restored", "Tenant restored", "A suspended tenant was restored.", "tenant"),
    _row("tenant.suspended", "Tenant suspended", "A tenant was suspended.", "tenant"),
    _row(
        "tenant.share.granted",
        "Tenant share granted",
        "A cross-tenant asset share was granted.",
        "tenant",
        "w",
    ),
    _row(
        "tenant.share.revoked",
        "Tenant share revoked",
        "A cross-tenant asset share was revoked.",
        "tenant",
        "w",
    ),
    _row("tenant.purged", "Tenant purged", "Tenant purge completed.", "tenant", "w"),
    _row(
        "platform.oauth_client.updated",
        "Shared OAuth app updated",
        "A system administrator saved a shared connector OAuth registration.",
        "system",
    ),
    _row(
        "tenant.oauth_client.updated",
        "Tenant OAuth app updated",
        "A tenant stored its own OAuth app for a connector provider.",
        "tenant",
    ),
    _row(
        "tenant.signup.credits_failed",
        "Signup AI credits delayed",
        "The initial AI credit grant failed. Lodge will retry automatically.",
        "tenant",
    ),
    _row(
        "tenant.signup.checkout_failed",
        "Signup checkout did not open",
        "A person chose a paid plan at signup but Stripe Checkout could not open. "
        "They are on the Free plan and can upgrade from Billing & Usage.",
        "tenant",
    ),
    _row(
        "tenant.usage.threshold",
        "Usage threshold reached",
        "A tenant reached 80% or 100% of an allowance.",
        "tenant",
    ),
    _row(
        "tenant.invoice.drafted",
        "Invoice drafted",
        "A tenant's monthly invoice draft is ready for review.",
        "tenant",
    ),
    _row(
        "tenant.billing.state",
        "Billing state changed",
        "A self-serve organization's payment failed, it became read-only, its plan ended, "
        "or billing was resolved.",
        "tenant",
    ),
    _row(
        "tenant.billing.trial_ending",
        "Trial ending",
        "A self-serve organization's free trial ends in three days.",
        "tenant",
    ),
    _row(
        "transform.agent_create",
        "Transform created",
        "An agent created a transform.",
        "transform",
        "a",
    ),
    _row(
        "transform.agent_edit",
        "Transform edited",
        "An agent edited a transform.",
        "transform",
        "wa",
    ),
    _row(
        "transform.agent_schedule",
        "Transform scheduled",
        "An agent scheduled a transform.",
        "transform",
        "a",
    ),
    _row(
        "transform.agent_update_inputs",
        "Transform inputs updated",
        "An agent updated transform inputs.",
        "transform",
        "a",
    ),
    _row(
        "transform.approval.approved",
        "Transform approval approved",
        "A transform approval was approved.",
        "transform",
        "wa",
    ),
    _row(
        "transform.approval.denied",
        "Transform approval denied",
        "A transform approval was denied.",
        "transform",
        "wa",
    ),
    _row(
        "transform.approval.proposed",
        "Transform approval proposed",
        "A transform approval was proposed.",
        "transform",
        "wa",
    ),
    _row("api_key.issued", "API key issued", "An API key was issued.", "api_key"),
    _row("api_key.revoked", "API key revoked", "An API key was revoked.", "api_key"),
    _row("api_key.rotated", "API key rotated", "An API key was rotated.", "api_key"),
    _row(
        "api_key.rotation_finalized",
        "API key rotation finalized",
        "An API key rotation finalized.",
        "api_key",
    ),
    _row(
        "api_key.scopes_changed",
        "API key scopes changed",
        "An API key's scopes were granted or revoked.",
        "api_key",
    ),
    _row(
        "comment.mentioned",
        "Comment mention",
        "A comment mention notification was created.",
        "comment",
        "w",
    ),
    _row(
        "glossary.term.proposed",
        "Glossary term proposed",
        "A glossary term was proposed for review.",
        "glossary",
    ),
    _row(
        "glossary.term.approved",
        "Glossary term approved",
        "A glossary term was approved.",
        "glossary",
    ),
    _row(
        "glossary.term.deprecated",
        "Glossary term deprecated",
        "A glossary term was deprecated.",
        "glossary",
    ),
    _row(
        "glossary.term.reinstated",
        "Glossary term reinstated",
        "A glossary term was reinstated.",
        "glossary",
    ),
    _row(
        "glossary.term.rejected",
        "Glossary term rejected",
        "A glossary term was rejected.",
        "glossary",
    ),
    _row(
        "webhook.test",
        "Webhook test",
        "Synthetic test event sent from the admin UI.",
        "webhook",
        "w",
    ),
)


def _spec_from_row(row: _EventRow) -> DomainEventSpec:
    verb, label, description, category, flags, canonical = row
    return DomainEventSpec(
        verb=verb,
        label=label,
        description=description,
        category=category,
        webhook_visible="w" in flags,
        deprecated="d" in flags,
        canonical_verb=canonical,
        requires_asset="a" in flags,
        requires_project="p" in flags,
    )


DOMAIN_EVENT_SPECS: tuple[DomainEventSpec, ...] = tuple(_spec_from_row(row) for row in _EVENT_ROWS)
DOMAIN_EVENT_REGISTRY: dict[str, DomainEventSpec] = {spec.verb: spec for spec in DOMAIN_EVENT_SPECS}

WEBHOOK_PATTERN_SPECS: tuple[DomainEventPatternSuggestion, ...] = (
    DomainEventPatternSuggestion("asset.*", "All asset events", "Matches every asset event."),
    DomainEventPatternSuggestion("asset.tag.*", "Asset tag events", "Matches asset tag events."),
    DomainEventPatternSuggestion(
        "asset.share.*", "Asset share events", "Matches asset share events."
    ),
    DomainEventPatternSuggestion(
        "document_workspace.*",
        "Document workspace events",
        "Matches document workspace events.",
    ),
    DomainEventPatternSuggestion("project.*", "All project events", "Matches project events."),
    DomainEventPatternSuggestion("realtime.*", "All realtime events", "Matches realtime events."),
    DomainEventPatternSuggestion("report.*", "All report events", "Matches report events."),
    DomainEventPatternSuggestion("tenant.*", "All tenant events", "Matches tenant events."),
    DomainEventPatternSuggestion(
        "tenant.share.*", "Tenant share events", "Matches tenant share events."
    ),
    DomainEventPatternSuggestion("*.revoked", "All revoke events", "Matches revoke events."),
)


def registered_event_verbs() -> set[str]:
    return set(DOMAIN_EVENT_REGISTRY)


def get_event_spec(spec_or_verb: DomainEventSpec | str) -> DomainEventSpec:
    if isinstance(spec_or_verb, DomainEventSpec):
        return spec_or_verb
    try:
        return DOMAIN_EVENT_REGISTRY[spec_or_verb]
    except KeyError as exc:
        raise ValueError(f"Unregistered DomainEvent verb: {spec_or_verb}") from exc


def webhook_event_specs() -> tuple[DomainEventSpec, ...]:
    return tuple(spec for spec in DOMAIN_EVENT_SPECS if spec.webhook_visible)


def webhook_pattern_suggestions() -> tuple[DomainEventPatternSuggestion, ...]:
    return WEBHOOK_PATTERN_SPECS


def assert_registered_verbs(verbs: Iterable[str]) -> None:
    missing = sorted(set(verbs) - registered_event_verbs())
    if missing:
        raise ValueError("Unregistered DomainEvent verbs: " + ", ".join(missing))


__all__ = [
    "DOMAIN_EVENT_REGISTRY",
    "DOMAIN_EVENT_SPECS",
    "WEBHOOK_PATTERN_SPECS",
    "DomainEventPatternSuggestion",
    "DomainEventSpec",
    "assert_registered_verbs",
    "get_event_spec",
    "registered_event_verbs",
    "webhook_event_specs",
    "webhook_pattern_suggestions",
]
