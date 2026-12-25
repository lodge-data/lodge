"""Shared low-level JSON-schema fragments for Automation Builder tool schemas."""

from __future__ import annotations


def _dependencies_schema(description: str) -> dict:
    return {
        "type": "array",
        "description": description,
        "items": {
            "oneOf": [
                {"type": "string"},
                {
                    "type": "object",
                    "properties": {
                        "node_key": {"type": "string"},
                        "key": {"type": "string"},
                        "function_key": {"type": "string"},
                        "required": {"type": "boolean"},
                        "on_failure": {"type": "string"},
                        "include_upstream": {"type": "boolean"},
                    },
                },
            ]
        },
    }


def _static_input_assets_schema(description: str) -> dict:
    return {
        "type": "array",
        "description": description,
        "items": {
            "type": "object",
            "properties": {
                "asset_kind": {"type": "string"},
                "asset_id": {"type": "string", "format": "uuid"},
                "role": {"type": "string"},
            },
            "required": ["asset_kind", "asset_id"],
        },
    }
