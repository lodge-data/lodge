"""Config spec for the Postgres source."""

from __future__ import annotations

from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec


def build_postgres_spec(connector_type: str) -> ConfigSpec:
    """Postgres' admin form schema."""

    return ConfigSpec(
        connector_type=connector_type,
        display_name="Postgres (read-only)",
        documentation_url="https://www.postgresql.org/docs/current/libpq-connect.html",
        supports_oauth=False,
        config_schema={
            "type": "object",
            "required": ["host", "database", "username", "tables"],
            "properties": {
                "display_name": {
                    "type": "string",
                    "title": "Display name",
                    "description": "Friendly name shown in the connector list.",
                },
                "host": {
                    "type": "string",
                    "title": "Host",
                    "description": "Your database host shows this, for example db.example.com.",
                },
                "port": {
                    "type": "integer",
                    "title": "Port",
                    "default": 5432,
                    "minimum": 1,
                    "maximum": 65535,
                },
                "database": {
                    "type": "string",
                    "title": "Database",
                },
                "username": {
                    "type": "string",
                    "title": "Username",
                    "description": "A read-only user is best. Lodge never changes your database.",
                },
                "schema": {
                    "type": "string",
                    "title": "Schema",
                    "default": "public",
                },
                "tables": {
                    "type": "array",
                    "title": "Tables",
                    "description": "The tables to bring in.",
                    "items": {"type": "string"},
                },
                "materialize_tables": {
                    "type": "boolean",
                    "title": "Bring rows in as tables",
                    "description": "Off keeps the older behavior: one document per row.",
                },
            },
        },
        credentials_schema={
            "type": "object",
            "required": ["password"],
            "properties": {
                "password": {
                    "type": "string",
                    "format": "password",
                    "title": "Password",
                    SECRET_MARKER: True,
                },
            },
        },
    )
