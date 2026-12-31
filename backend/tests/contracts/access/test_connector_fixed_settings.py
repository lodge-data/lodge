"""Every setting that says where a saved key is sent is fixed or held to its host."""

import re

from backend.core.connectors.security.key_reuse import key_url_fields
from backend.core.connectors.security.owner_changes import _KEY_DESTINATION, fixed_settings
from backend.core.connectors.sources import SourceRegistry

_ADDRESS = re.compile(
    r"^(host|hostname|endpoint|server|port|username|account|account_url|tenant|system|domain"
    r"|transport|mqtt|\w*base_url|\w*site_url|server_url)$"
)


def test_no_address_of_a_saved_key_can_be_changed_like_an_ordinary_setting():
    loose = []
    for connector_type in SourceRegistry.list_types():
        spec = SourceRegistry.get(connector_type).spec()
        if spec.supports_oauth or not spec.credentials_schema.get("properties"):
            continue
        held = fixed_settings(connector_type) | set(key_url_fields(connector_type))
        loose += [
            f"{connector_type}.{name}"
            for name in spec.config_schema.get("properties", {})
            if _ADDRESS.match(name) and name not in held
        ]
    assert loose == []


def test_every_fixed_setting_exists():
    for connector_type, names in _KEY_DESTINATION.items():
        properties = SourceRegistry.get(connector_type).spec().config_schema["properties"]
        assert set(names) & set(properties) or not names, connector_type


#: Types with nothing to choose besides the login itself. "Switch account" covers those.
#: Add one only when a person truly has nothing to pick, never to get this test to pass.
_NOTHING_TO_CHANGE = {
    "google_directory",
    "lodge_sms",
    "netsuite",
    "oracle_fusion",
    "salesforce",
    "sap_s4hana",
    "servicenow",
}


def test_every_connection_can_be_changed_after_setup():
    """A new type gets the change dialog from its schema; it may not ship without one."""
    stuck = set()
    for connector_type in SourceRegistry.list_types():
        properties = SourceRegistry.get(connector_type).spec().config_schema.get("properties", {})
        if not set(properties) - {"display_name"} - fixed_settings(connector_type):
            stuck.add(connector_type)
    assert stuck == _NOTHING_TO_CHANGE, (
        "People must be able to change what a connection reads without making a new one. "
        "Declare those choices in config_schema."
    )
