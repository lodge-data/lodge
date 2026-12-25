"""Interop adapters that translate Lodge's internal lineage
+ catalog state into externally-recognized standards.

OpenLineage event emission lets institutional triple stores
(Marquez, OpenLineage proxy, DataHub Spark listener) ingest
Lodge lineage without custom connector code on their side.

Inbound OpenLineage consumption, DataHub / OpenMetadata pushes,
and OAI-PMH harvester endpoints round out the adapter set.

The schema.org/Dataset JSON-LD adapter surfaces research
publications in Google Dataset Search and similar discovery
indexers.
"""

from backend.modules.interop.datahub import (
    ASPECT_DATASET_PROPERTIES,
    ASPECT_OWNERSHIP,
    DataHubPusher,
    DataHubPushResult,
    build_dataset_properties_aspect,
    build_mcp,
    build_ownership_aspect,
    dataset_urn,
)
from backend.modules.interop.datahub import (
    InvalidEnvError as DataHubInvalidEnvError,
)
from backend.modules.interop.datahub import (
    InvalidPlatformError as DataHubInvalidPlatformError,
)
from backend.modules.interop.jsonld import (
    DATASET_TYPE,
    SCHEMA_ORG_CONTEXT,
    build_dataset_jsonld,
    dumps_jsonld_safe_for_embed,
)
from backend.modules.interop.openlineage import (
    EVENT_TYPE_ABORT,
    EVENT_TYPE_COMPLETE,
    EVENT_TYPE_FAIL,
    EVENT_TYPE_START,
    HttpPoster,
    OpenLineageEmitter,
    build_run_event,
    job_namespace,
)
from backend.modules.interop.openlineage_inbound import (
    MAX_PAYLOAD_BYTES,
    DuplicateEventError,
    IngestResult,
    InvalidEventError,
    ingest,
    list_events,
    validate_event,
)
from backend.modules.interop.openmetadata import (
    InvalidServiceNameError as OpenMetadataInvalidServiceNameError,
)
from backend.modules.interop.openmetadata import (
    OpenMetadataPusher,
    OpenMetadataPushResult,
    build_container_body,
    container_fqn,
)

__all__ = [
    "ASPECT_DATASET_PROPERTIES",
    "ASPECT_OWNERSHIP",
    "DATASET_TYPE",
    "EVENT_TYPE_ABORT",
    "EVENT_TYPE_COMPLETE",
    "EVENT_TYPE_FAIL",
    "EVENT_TYPE_START",
    "DataHubInvalidEnvError",
    "DataHubInvalidPlatformError",
    "DataHubPushResult",
    "DataHubPusher",
    "DuplicateEventError",
    "HttpPoster",
    "IngestResult",
    "InvalidEventError",
    "MAX_PAYLOAD_BYTES",
    "OpenLineageEmitter",
    "OpenMetadataInvalidServiceNameError",
    "OpenMetadataPushResult",
    "OpenMetadataPusher",
    "SCHEMA_ORG_CONTEXT",
    "build_container_body",
    "build_dataset_jsonld",
    "build_dataset_properties_aspect",
    "build_mcp",
    "build_ownership_aspect",
    "build_run_event",
    "container_fqn",
    "dataset_urn",
    "dumps_jsonld_safe_for_embed",
    "ingest",
    "job_namespace",
    "list_events",
    "validate_event",
]
