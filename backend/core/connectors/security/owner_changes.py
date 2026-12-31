"""What a login's owner may change after setup, without connecting again.

Setup records the owner's choices as the login's reach, and everyone else stays inside it.
The owner made that choice, so signed in themselves they may change it: pick more channels,
another table, a different date. What stays fixed is where the key is sent and who it signs
in as. Those change with the key, so a saved key is never sent somewhere new.
"""

from __future__ import annotations

from typing import Any

from backend.core.connectors.security.accounts import _EXECUTION_SETTINGS, denied
from backend.models.connectors.accounts import ConnectorAccount

#: Recorded by signing in, so only signing in again changes them.
SIGN_IN_RECORDED: dict[str, tuple[str, ...]] = {"slack": ("workspace_id",)}

_DATABASE = ("endpoint", "port", "username")
#: Where each key is sent, and who it signs in as. An address given as a URL is instead
#: held to the host the key was saved for (`require_same_hosts`), so its path may change.
_KEY_DESTINATION: dict[str, tuple[str, ...]] = {
    "azure_blob": ("account_url",),
    "azure_sql": _DATABASE,
    "bigquery": (),
    "cosmos_db": ("account",),
    "databricks": _DATABASE,
    "epicor": ("authentication",),
    "machine_telemetry": ("transport", "mqtt"),
    "managed_mysql": _DATABASE,
    "managed_postgres": _DATABASE,
    "netsuite": ("account",),
    "oracle_fusion": ("hostname",),
    "postgres_readonly": ("host", "port", "username"),
    "redshift": _DATABASE,
    "salesforce": ("hostname",),
    "sap_s4hana": ("system",),
    "servicenow": ("hostname",),
    "snowflake": _DATABASE,
    "workday": ("hostname", "tenant"),
}


def fixed_settings(connector_type: str) -> set[str]:
    """The settings that change only with the key or the sign-in."""
    from backend.core.connectors.sources import SourceRegistry

    spec = SourceRegistry.get(connector_type).spec()
    named = {*SIGN_IN_RECORDED.get(connector_type, ()), *_KEY_DESTINATION.get(connector_type, ())}
    if spec.auth:
        named |= spec.auth.setting_keys()
    return named & set(spec.config_schema.get("properties", {}))


def owner_reach(account: ConnectorAccount, config: dict[str, Any]) -> dict[str, Any]:
    """The login's reach once its owner has chosen ``config`` for one of its connections.

    Items join the ones already reachable, so the login's other connections keep theirs. Any
    other setting is replaced. Raises when ``config`` would change a fixed setting.
    """
    from backend.core.connectors.security.key_reuse import require_same_hosts

    reach = dict(account.resource_config or {})
    require_same_hosts(account.connector_type, reach, config)
    fixed = fixed_settings(account.connector_type)
    for key in set(reach) | set(config):
        before, after = reach.get(key), config.get(key)
        if before == after or (_blank(before) and _blank(after)):
            continue
        if key in fixed:
            raise denied(
                f"{key.replace('_', ' ').capitalize()} is part of the login, so it can't "
                "change here. Use Switch account to connect a different login."
            )
        if key == "resource_labels":
            reach[key] = {**(before or {}), **(after or {})}
        elif key in _EXECUTION_SETTINGS:
            continue
        elif before and after and isinstance(before, list) and isinstance(after, list):
            reach[key] = [*before, *(item for item in after if item not in before)]
        elif _blank(after):
            reach.pop(key, None)
        else:
            reach[key] = after
    return reach


def _blank(value: Any) -> bool:
    return value in (None, "", [])


__all__ = ["SIGN_IN_RECORDED", "fixed_settings", "owner_reach"]
