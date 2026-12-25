"""ConfigSpec construction for the iCloud Contacts connector."""

from __future__ import annotations

from backend.core.connectors.sources.icloud_contacts.config import (
    _DEFAULT_MAX_CONTACTS,
    _DEFAULT_SERVER_URL,
    _MAX_CONTACT_LIMIT,
)
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec


def icloud_contacts_config_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="iCloud Contacts",
        documentation_url="https://support.apple.com/102654",
        config_schema={
            "type": "object",
            "properties": {
                "server_url": {
                    "type": "string",
                    "format": "uri",
                    "title": "CardDAV server URL",
                    "description": (
                        "iCloud Contacts CardDAV base URL. Defaults to "
                        "https://contacts.icloud.com/. Use the China URL if your "
                        "Apple Account is hosted there."
                    ),
                    "default": _DEFAULT_SERVER_URL,
                },
                "addressbook_url": {
                    "type": "string",
                    "format": "uri",
                    "title": "Address book URL",
                    "description": (
                        "Optional explicit CardDAV address book URL. Leave blank to "
                        "discover the default Contacts address book."
                    ),
                },
                "addressbook_name": {
                    "type": "string",
                    "title": "Address book name",
                    "description": (
                        "Optional display-name filter when the account has multiple "
                        "address books. Leave blank to pick the first Contacts book."
                    ),
                },
                "max_contacts": {
                    "type": "integer",
                    "title": "Contact limit",
                    "description": "Maximum contacts to ingest per sync.",
                    "default": _DEFAULT_MAX_CONTACTS,
                    "minimum": 1,
                    "maximum": _MAX_CONTACT_LIMIT,
                },
                "materialize_table": {
                    "type": "boolean",
                    "title": "Materialize contacts table",
                    "description": (
                        "When enabled, contacts land as a DataTable snapshot. When "
                        "disabled, contacts are ingested as text Documents."
                    ),
                    "default": True,
                },
            },
        },
        credentials_schema={
            "type": "object",
            "title": "Apple Account",
            "required": ["apple_id", "app_specific_password"],
            "properties": {
                "apple_id": {
                    "type": "string",
                    "format": "email",
                    "title": "Apple Account email",
                    "description": "Apple Account email used for iCloud Contacts.",
                },
                "app_specific_password": {
                    "type": "string",
                    "format": "password",
                    "title": "App-specific password",
                    "description": "Apple app-specific password created at account.apple.com.",
                    SECRET_MARKER: True,
                },
            },
        },
        features={
            "supports_check_connection": True,
            "supports_incremental": False,
            "default_state_mode": "internal",
            "trigger_modes": ["scheduled", "manual"],
            "default_sync_interval_minutes": 1440,
            "minimum_sync_interval_minutes": 60,
            "protocol": "carddav",
            "rate_limit_notes": (
                "CardDAV sync reads the selected address book and writes a full "
                "DataTable snapshot, so hourly-or-daily schedules are recommended."
            ),
        },
        handler_categories=[],
    )
