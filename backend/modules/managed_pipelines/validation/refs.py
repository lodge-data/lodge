"""Reference and node-config validation helpers for managed pipelines."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlmodel import Session

from backend.models.automation import Function
from backend.models.communications.webhook_subscriptions import WebhookSubscription
from backend.models.connectors.configs import ConnectorConfig
from backend.models.modeling.lifecycle import ModelAsset, ModelComputeProfile, ModelVersion
from backend.models.modeling.lifecycle_enums import ModelVersionState
from backend.models.pipelines.schemas import ManagedPipelineNodeSpec
from backend.models.projects.projects import Project
from backend.models.tables.data_quality_rules import DataQualityRule
from backend.models.tables.data_tables import DataTable
from backend.models.transforms.storage import Transform
from backend.models.video import VideoAsset
from backend.modules.asset_graph.core.downstream_policy import DOWNSTREAM_POLICIES
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.model_parameters import step_parameters
from backend.modules.managed_pipelines.nodes.base import (
    all_base_node_types,
    base_definition_for_node_type,
)
from backend.modules.managed_pipelines.nodes.enrichment import (
    WEB_ENRICH_MAX_RESULTS_PER_ROW,
)
from backend.modules.managed_pipelines.nodes.model_training import (
    MAX_RUNTIME_SECONDS,
    MIN_RUNTIME_SECONDS,
)
from backend.modules.managed_pipelines.nodes.registry import definition_for_node_config
from backend.modules.managed_pipelines.ontology_query_filters import (
    ONTOLOGY_QUERY_MAX_LIMIT,
    parse_linked_to,
    parse_object_state,
    parse_query_property_filters,
)
from backend.modules.managed_pipelines.typed_io import (
    UPSTREAM_KEY,
)
from backend.modules.managed_pipelines.validation.connector_config import (
    CONNECTOR_NODE_CONFIG_KEY,
    _validate_stream_analytics_config,
    validate_connector_input_bindings,
    validate_connector_node_config,
)
from backend.modules.managed_pipelines.validation.primitives import (
    ConfigShape,
    coerce_uuid,
    require_project_asset_ref,
    require_project_row,
    require_tenant_row,
    tenant_matches,
    validate_config_shape,
)


def normalize_transform_operation_overrides_for_pipeline(
    transform: Transform,
    operation_config_overrides: Any,
) -> dict[str, Any]:
    """Reject operation overrides; they only ever applied to managed kinds.

    Managed transform kinds were removed, so a pipeline node may no longer
    carry ``operation_config_overrides``. Empty values normalize to ``{}``
    (callers pop the key); anything else fails loud instead of being
    silently dropped.
    """
    if operation_config_overrides in (None, {}):
        return {}
    raise ManagedPipelineValidationError(
        "operation_config_overrides were removed with managed transform "
        "kinds; code transforms do not accept overrides"
    )


def validate_node_config(
    session: Session,
    project: Project,
    node: ManagedPipelineNodeSpec,
) -> None:
    if node.node_type not in all_base_node_types():
        raise ManagedPipelineValidationError(f"node {node.node_key!r} has unknown type")
    config = node.config or {}
    from backend.modules.managed_pipelines.connections import node_connection_requirement

    node_connection_requirement(node)
    definition = definition_for_node_config(
        node.node_type,
        config,
    ) or base_definition_for_node_type(node.node_type)
    if definition is None:
        raise ManagedPipelineValidationError(f"node {node.node_key!r} has unknown type")
    shape = ConfigShape(
        required=definition.executable_required_config,
        optional=definition.optional_config | frozenset({"connection", "connector_id"}),
    )
    label = f"node {node.node_key!r}"
    missing_required = [
        key for key in shape.required if key not in config or config.get(key) in (None, "")
    ]
    if missing_required and not node.enabled:
        return
    validate_config_shape(label=label, config=config, shape=shape)
    if "identity_guard" in config:
        from backend.modules.managed_pipelines.identity_guard import validate_identity_guard_shape

        validate_identity_guard_shape(config["identity_guard"])

    match node.node_type:
        case "connector_sync":
            connector_id = coerce_uuid(config["connector_id"], "connector_id")
            connector = require_project_row(
                session,
                ConnectorConfig,
                connector_id,
                project,
                "connector_id",
            )
            connector_type = config.get("connector_type")
            if connector_type is not None and connector_type != connector.connector_type:
                raise ManagedPipelineValidationError(
                    "connector_type must match the referenced connector"
                )
            if "stream_names" in config and not isinstance(config["stream_names"], list):
                raise ManagedPipelineValidationError("stream_names must be a list")
            dispatch_mode = config.get("dispatch_mode")
            if dispatch_mode is not None and dispatch_mode not in {"observe", "pipeline"}:
                raise ManagedPipelineValidationError(
                    "dispatch_mode must be either 'observe' or 'pipeline'"
                )
            if "skip_border_ontology" in config and not isinstance(
                config["skip_border_ontology"], bool
            ):
                raise ManagedPipelineValidationError("skip_border_ontology must be a boolean")
            connector_config = validate_connector_node_config(
                connector,
                config.get(CONNECTOR_NODE_CONFIG_KEY),
            )
            if connector_config or CONNECTOR_NODE_CONFIG_KEY in config:
                node.config = {**config, CONNECTOR_NODE_CONFIG_KEY: connector_config}
            validate_connector_input_bindings(config)
        case "datatable_materialization":
            datatable_id_value = config.get("datatable_id")
            upstream_node_key_value = config.get(UPSTREAM_KEY)
            has_datatable_id = datatable_id_value not in (None, "")
            has_upstream_node_key = upstream_node_key_value not in (None, "")
            has_dependency = bool(node.dependencies)
            if not has_datatable_id and not has_upstream_node_key and not has_dependency:
                raise ManagedPipelineValidationError(
                    "datatable_materialization requires datatable_id, "
                    "upstream_node_key, or a dependency"
                )
            if has_datatable_id:
                datatable_id = coerce_uuid(datatable_id_value, "datatable_id")
                require_project_row(session, DataTable, datatable_id, project, "datatable_id")
            if UPSTREAM_KEY in config and not has_upstream_node_key:
                raise ManagedPipelineValidationError(
                    "datatable_materialization upstream_node_key must be a non-empty string"
                )
        case "transform_run":
            transform_id = coerce_uuid(config["transform_id"], "transform_id")
            transform = require_project_row(
                session,
                Transform,
                transform_id,
                project,
                "transform_id",
            )
            downstream_policy = config.get("downstream_policy")
            if downstream_policy is not None and str(downstream_policy) not in DOWNSTREAM_POLICIES:
                raise ManagedPipelineValidationError(
                    f"downstream_policy must be one of: {sorted(DOWNSTREAM_POLICIES)}"
                )
            normalized_overrides = normalize_transform_operation_overrides_for_pipeline(
                transform,
                config.get("operation_config_overrides"),
            )
            if normalized_overrides or "operation_config_overrides" in config:
                node.config = {**config}
                if normalized_overrides:
                    node.config["operation_config_overrides"] = normalized_overrides
                else:
                    node.config.pop("operation_config_overrides", None)
        case "model_predict":
            version_id = coerce_uuid(config["model_version_id"], "model_version_id")
            version = require_project_row(
                session,
                ModelVersion,
                version_id,
                project,
                "model_version_id",
            )
            if version.state != "approved":
                raise ManagedPipelineValidationError(
                    "model_version_id must reference an approved model version"
                )
            if config.get("compute_profile_id") not in (None, ""):
                profile_id = coerce_uuid(config["compute_profile_id"], "compute_profile_id")
                require_tenant_row(
                    session,
                    ModelComputeProfile,
                    profile_id,
                    project,
                    "compute_profile_id",
                )
            sources = [
                key
                for key in ("input_datatable_id", UPSTREAM_KEY, "prediction_video_id")
                if config.get(key) not in (None, "")
            ]
            if len(sources) != 1:
                raise ManagedPipelineValidationError(
                    "model_predict requires exactly one of input_datatable_id, "
                    "upstream_node_key or prediction_video_id"
                )
            source = sources[0]
            if source == "input_datatable_id":
                table_id = coerce_uuid(config[source], source)
                require_project_row(session, DataTable, table_id, project, source)
            elif source == UPSTREAM_KEY and not isinstance(config[source], str):
                raise ManagedPipelineValidationError("upstream_node_key must be a string")
            elif source == "prediction_video_id":
                video_id = coerce_uuid(config[source], source)
                video = require_project_row(session, VideoAsset, video_id, project, source)
                if video.archived_at is not None:
                    raise ManagedPipelineValidationError(
                        "prediction_video_id references an archived video"
                    )
                model = session.get(ModelAsset, version.model_id)
                if model is None or model.task_type != "video_events":
                    raise ManagedPipelineValidationError(
                        "prediction_video_id requires a video events model"
                    )
            context_sources = [
                key
                for key in ("context_datatable_id", "context_upstream_node_key")
                if config.get(key) not in (None, "")
            ]
            if len(context_sources) > 1:
                raise ManagedPipelineValidationError(
                    "model_predict takes at most one of context_datatable_id or "
                    "context_upstream_node_key"
                )
            if context_sources and source != "prediction_video_id":
                raise ManagedPipelineValidationError(
                    "a context table accompanies a prediction_video_id only"
                )
            if context_sources == ["context_datatable_id"]:
                context_id = coerce_uuid(config["context_datatable_id"], "context_datatable_id")
                require_project_row(session, DataTable, context_id, project, "context_datatable_id")
            from backend.modules.modeling.prediction_mappings import (
                PredictionMappingError,
                checked_template_id,
                template_mapping,
            )

            step_parameters(config.get("parameters"))

            try:
                template_id = checked_template_id(
                    session,
                    config.get("output_mapping_template_id"),
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                )
                if "identity_guard" in config:
                    if template_id is None:
                        raise ManagedPipelineValidationError(
                            "Record identity guard requires an output mapping template"
                        )
                    from backend.modules.managed_pipelines.identity_guard import (
                        validate_identity_guard,
                    )

                    template = template_mapping(
                        session, template_id, project_id=project.id, tenant_id=project.tenant_id
                    )
                    validate_identity_guard(config["identity_guard"], template)
            except PredictionMappingError as exc:
                raise ManagedPipelineValidationError(str(exc)) from exc
            if context_sources == ["context_upstream_node_key"] and not isinstance(
                config["context_upstream_node_key"], str
            ):
                raise ManagedPipelineValidationError("context_upstream_node_key must be a string")
        case "model_train":
            _validate_model_train(session, project, config)
        case "video_annotations":
            from backend.modules.managed_pipelines.video_markers_runtime import (
                settings_from_config as video_marker_settings,
            )

            marker_settings = video_marker_settings(config)
            video = require_project_row(
                session, VideoAsset, marker_settings.video_id, project, "video_id"
            )
            if video.archived_at is not None:
                raise ManagedPipelineValidationError("video_id references an archived video")
        case "function_run":
            function_id = coerce_uuid(config["function_id"], "function_id")
            function = require_project_row(
                session,
                Function,
                function_id,
                project,
                "function_id",
            )
            if function.archived_at is not None:
                raise ManagedPipelineValidationError("function_id references an archived function")
            settings = config.get("settings")
            if settings is not None and not isinstance(settings, dict):
                raise ManagedPipelineValidationError("settings must be an object")
            # Deliberately not validating settings completeness here: an
            # operator adds the step first and fills its settings after, and
            # the inspector reports that as configuration_required. Run start
            # is the gate that refuses an incomplete function node.
            _validate_static_input_assets(session, project, config.get("static_input_assets"))
        case "ontology_query":
            limit = config.get("limit")
            if limit is not None and (
                not isinstance(limit, int) or limit < 1 or limit > ONTOLOGY_QUERY_MAX_LIMIT
            ):
                raise ManagedPipelineValidationError(
                    f"limit must be an integer from 1 to {ONTOLOGY_QUERY_MAX_LIMIT}"
                )
            parse_query_property_filters(config.get("property_filters"))
            parse_linked_to(config.get("linked_to"))
            parse_object_state(config.get("object_state"))
        case "geocode":
            for key in ("address_field", "query_template", "output_prefix", UPSTREAM_KEY):
                value = config.get(key)
                if value is not None and not isinstance(value, str):
                    raise ManagedPipelineValidationError(f"{key} must be a string")
            query_template = config.get("query_template")
            if isinstance(query_template, str) and not query_template.strip():
                raise ManagedPipelineValidationError("query_template must be a non-empty string")
        case "web_enrich":
            query_template = config.get("query_template")
            if not isinstance(query_template, str) or not query_template.strip():
                raise ManagedPipelineValidationError("query_template must be a non-empty string")
            results_per_row = config.get("results_per_row")
            if results_per_row is not None and (
                not isinstance(results_per_row, int)
                or isinstance(results_per_row, bool)
                or results_per_row < 1
                or results_per_row > WEB_ENRICH_MAX_RESULTS_PER_ROW
            ):
                raise ManagedPipelineValidationError(
                    f"results_per_row must be an integer from 1 to {WEB_ENRICH_MAX_RESULTS_PER_ROW}"
                )
            for key in ("output_prefix", UPSTREAM_KEY):
                value = config.get(key)
                if value is not None and not isinstance(value, str):
                    raise ManagedPipelineValidationError(f"{key} must be a string")
        case "agent_run":
            _validate_static_input_assets(session, project, config.get("static_input_assets"))
        case "stream_analytics":
            _validate_static_input_assets(session, project, config.get("static_input_assets"))
            _validate_stream_analytics_config(config)
        case "quality_check":
            rule_id = coerce_uuid(config["rule_id"], "rule_id")
            rule = require_tenant_row(session, DataQualityRule, rule_id, project, "rule_id")
            # A rule has no project of its own; the asset it checks does.
            require_project_asset_ref(
                session, asset_kind=rule.asset_kind, asset_id=rule.asset_id, project=project
            )
        case "notification":
            from backend.modules.managed_pipelines.validation.notification_refs import (
                validate_notification_config,
            )

            validate_notification_config(session, project, config)
        case "connector_write":
            from backend.modules.managed_pipelines.runtime.connector_writeback import (
                validate_connector_write_config,
            )

            validate_connector_write_config(session, project, config)
        case "external_webhook":
            webhook_id = coerce_uuid(config["webhook_subscription_id"], "webhook_subscription_id")
            webhook = require_tenant_row(
                session,
                WebhookSubscription,
                webhook_id,
                project,
                "webhook_subscription_id",
            )
            if webhook.project_id is not None and webhook.project_id != project.id:
                raise ManagedPipelineValidationError(
                    "webhook_subscription_id belongs to a different project"
                )


def _validate_static_input_assets(
    session: Session,
    project: Project,
    raw_assets: Any,
) -> None:
    if raw_assets is None:
        return
    if not isinstance(raw_assets, list):
        raise ManagedPipelineValidationError("static_input_assets must be a list")
    for index, raw in enumerate(raw_assets):
        if not isinstance(raw, Mapping):
            raise ManagedPipelineValidationError("static_input_assets entries must be objects")
        asset_kind = str(raw.get("asset_kind") or "").strip()
        if not asset_kind:
            raise ManagedPipelineValidationError(
                f"static_input_assets[{index}].asset_kind is required"
            )
        asset_id = coerce_uuid(
            raw.get("asset_id"),
            f"static_input_assets[{index}].asset_id",
        )
        require_project_asset_ref(
            session,
            asset_kind=asset_kind,
            asset_id=asset_id,
            project=project,
        )


__all__ = [
    "CONNECTOR_NODE_CONFIG_KEY",
    "ConfigShape",
    "coerce_uuid",
    "normalize_transform_operation_overrides_for_pipeline",
    "require_project_asset_ref",
    "require_project_row",
    "require_tenant_row",
    "tenant_matches",
    "validate_config_shape",
    "validate_node_config",
]


def _validate_model_train(session: Session, project: Project, config: dict[str, Any]) -> None:
    model_id = coerce_uuid(config["model_id"], "model_id")
    model = require_project_row(session, ModelAsset, model_id, project, "model_id")
    if model.archived_at is not None:
        raise ManagedPipelineValidationError("model_id references an archived model")
    if config.get("source_model_version_id") not in (None, ""):
        if model.task_type != "video_events":
            raise ManagedPipelineValidationError(
                "only a code bundle (video events) model trains from a source version"
            )
        version_id = coerce_uuid(config["source_model_version_id"], "source_model_version_id")
        version = require_project_row(
            session, ModelVersion, version_id, project, "source_model_version_id"
        )
        if version.model_id != model.id or version.state == ModelVersionState.RETIRED.value:
            raise ManagedPipelineValidationError(
                "source_model_version_id must be a version of this model that is not retired"
            )
    if config.get("compute_profile_id") not in (None, ""):
        profile_id = coerce_uuid(config["compute_profile_id"], "compute_profile_id")
        require_tenant_row(session, ModelComputeProfile, profile_id, project, "compute_profile_id")
    tables = {}
    for key in ("training_datatable_id", "evaluation_datatable_id"):
        if config.get(key) not in (None, ""):
            tables[key] = coerce_uuid(config[key], key)
            require_project_row(session, DataTable, tables[key], project, key)
    if len(tables) == 2 and len(set(tables.values())) == 1:
        raise ManagedPipelineValidationError(
            "the held-out table must be a different table from the training table"
        )
    if "training_datatable_id" not in tables and config.get(UPSTREAM_KEY) in (None, ""):
        raise ManagedPipelineValidationError(
            "model_train needs a training table: choose one or connect the step that produces it"
        )
    if config.get(UPSTREAM_KEY) not in (None, "") and not isinstance(config[UPSTREAM_KEY], str):
        raise ManagedPipelineValidationError("upstream_node_key must be a string")
    runtime = config.get("max_runtime_seconds")
    if runtime not in (None, "") and (
        isinstance(runtime, bool)
        or not isinstance(runtime, int)
        or not MIN_RUNTIME_SECONDS <= runtime <= MAX_RUNTIME_SECONDS
    ):
        raise ManagedPipelineValidationError(
            "max_runtime_seconds must be a whole number from "
            f"{MIN_RUNTIME_SECONDS} to {MAX_RUNTIME_SECONDS}"
        )
    if not isinstance(config.get("train_when_unchanged", False), bool):
        raise ManagedPipelineValidationError("train_when_unchanged must be true or false")
    step_parameters(config.get("parameters"))
