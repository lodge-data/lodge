"""Provider destination node: explicit records through reviewed writeback."""

from backend.modules.managed_pipelines.nodes.types import PipelineNodeDefinition, PipelineNodePort

CONNECTOR_WRITE_NODE = PipelineNodeDefinition(
    key="writeback:connector",
    node_type="connector_write",
    category="output",
    label="Write to a connected app",
    description=(
        "Create, update, or remove a record in a connected app such as Slack, Asana, "
        "Google Sheets, HubSpot, or QuickBooks."
    ),
    icon="upload",
    color="emerald",
    runtime_handler="connector_write",
    input_ports=(
        PipelineNodePort(
            key="record",
            label="Record",
            asset_kind="primitive_asset_bundle",
            direction="input",
            required=False,
            binding_config_key="upstream_node_key",
        ),
    ),
    draft_config_schema={
        "type": "object",
        "properties": {
            "connector_type": {"type": "string", "title": "App"},
            "connector_id": {
                "type": "string",
                "format": "uuid",
                "title": "Connection",
                "x-lodge-picker": "writable_connection",
            },
            "record_type": {"type": "string", "title": "Record type"},
            "operation": {"type": "string", "title": "Operation", "default": "create"},
            "record": {
                "type": "object",
                "title": "Fixed record fields",
                "x-lodge-picker": "named_values",
                "x-lodge-empty-label": (
                    "No fixed fields. Each run writes the record from the previous step."
                ),
                "description": "Write these fields instead of the previous step's record.",
            },
            "record_key": {
                "type": "string",
                "title": "Record key",
                "description": "Stable source identifier that prevents duplicate writes.",
            },
            "review_required": {"type": "boolean", "default": True},
            "upstream_node_key": {"type": "string"},
        },
        "required": ["connector_type", "connector_id", "record_type", "operation", "record_key"],
    },
    executable_required_config=frozenset(
        {"connector_type", "connector_id", "record_type", "operation", "record_key"}
    ),
    optional_config=frozenset({"review_required", "upstream_node_key", "record"}),
    default_config={"operation": "create", "review_required": True},
)
