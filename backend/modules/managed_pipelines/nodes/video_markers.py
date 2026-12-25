"""The node that places a pipeline's timed results as markers on a video."""

from __future__ import annotations

from backend.models.pipelines import ManagedPipelineNodeType
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.nodes.constants import (
    NODE_PROGRESS_EVENT,
    PRIMITIVE_ASSET_BUNDLE,
    UPSTREAM_NODE_FIELD_SCHEMA,
)
from backend.modules.managed_pipelines.nodes.ontology_writeback import (
    ENTITY_MATCH_SCHEMA_PROPERTIES,
)
from backend.modules.managed_pipelines.nodes.types import (
    PipelineNodeDefinition,
    PipelineNodePort,
)
from backend.modules.managed_pipelines.typed_io import UPSTREAM_KEY

VIDEO_MARKERS_NODE_DEFINITIONS: tuple[PipelineNodeDefinition, ...] = (
    PipelineNodeDefinition(
        key="video:markers",
        node_type=ManagedPipelineNodeType.VIDEO_ANNOTATIONS.value,
        category="output",
        label="Publish video markers",
        description=(
            "Place one marker per incoming row on a video's timeline, at the time "
            "(or time range) a column holds. Each run replaces the markers this "
            "step placed before and keeps every marker people added. Markers can "
            "link to the entity each row names."
        ),
        icon="video",
        color="rose",
        draft_config_schema={
            "type": "object",
            "properties": {
                "video_id": {
                    "type": "string",
                    "format": "uuid",
                    "title": "Video",
                    "description": (
                        "Video to mark. Bind it to the trigger payload to mark "
                        "whichever video started the run."
                    ),
                    "x-lodge-picker": "video",
                },
                "label": {
                    "type": "string",
                    "title": "Marker label",
                    "description": (
                        "Text of each marker. {column} inserts that column's value, "
                        "for example: Possession #{possession_index}."
                    ),
                },
                "start_field": {
                    "type": "string",
                    "title": "Time column",
                    "description": (
                        "Column holding the marker's time in seconds from the start "
                        "of the video. A column holding a list of times places one "
                        "marker per time."
                    ),
                },
                "end_field": {
                    "type": "string",
                    "title": "End time column",
                    "description": (
                        "Optional. Column holding the end of a time range, in "
                        "seconds. Leave empty for point markers."
                    ),
                },
                "note": {
                    "type": "string",
                    "title": "Marker note",
                    "description": "Optional note on each marker. {column} works here too.",
                },
                "entity_type": {
                    "type": "string",
                    "title": "Link to entity type",
                    "description": (
                        "Optional. Link each marker to the entity of this type that "
                        "its row names. Rows that name no entity still get a marker."
                    ),
                    "x-lodge-picker": "entity_type",
                },
                **ENTITY_MATCH_SCHEMA_PROPERTIES,
                "corrected_start_property": {
                    "type": "string",
                    "title": "Corrected start property",
                    "description": (
                        "Optional. When a person moves one of this step's markers, "
                        "write its new time to this property of the linked entity, "
                        "for example reviewed_start_video_s."
                    ),
                },
                "corrected_end_property": {
                    "type": "string",
                    "title": "Corrected end property",
                    "description": (
                        "Optional. When a person moves the end of one of this step's "
                        "range markers, write its new end time to this property."
                    ),
                },
                "corrected_times_property": {
                    "type": "string",
                    "title": "Corrected times property",
                    "description": (
                        "Optional. For a time column holding a list: when a person "
                        "moves or deletes one of this step's markers, write the "
                        "times of the entity's remaining markers from this step to "
                        "this property, as a list."
                    ),
                },
                "match_field": {
                    "type": "string",
                    "title": "Match column",
                    "description": (
                        "Column holding the entity id, name, or property value. "
                        "Defaults to the identity property's name."
                    ),
                },
                UPSTREAM_KEY: UPSTREAM_NODE_FIELD_SCHEMA,
            },
        },
        executable_required_config=frozenset({"video_id", "label", "start_field"}),
        optional_config=frozenset(
            {
                "end_field",
                "note",
                "entity_type",
                "match_by",
                "match_field",
                "match_property",
                "corrected_start_property",
                "corrected_end_property",
                "corrected_times_property",
                UPSTREAM_KEY,
            }
        ),
        input_ports=(
            PipelineNodePort(
                key="rows",
                label="Rows",
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                direction="input",
                cardinality="many",
                required=False,
            ),
        ),
        output_ports=(
            PipelineNodePort(
                key="workspace",
                label="Video workspace",
                asset_kind=AssetKind.VIDEO_WORKSPACE.value,
                direction="output",
                cardinality="one",
            ),
        ),
        emitted_events=("video_workspace.markers_published",),
        progress_events=(NODE_PROGRESS_EVENT,),
        runtime_handler="video_annotations",
    ),
)
