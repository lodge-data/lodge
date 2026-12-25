"""Static config-scoped instance identity definitions for connector login resolution."""

from __future__ import annotations

INSTANCE_IDENTITY_SPECS: dict[str, tuple[str, tuple[str, ...], str]] = {
    "cosmos_db": (
        "The Cosmos DB account the settings name; its key only opens that account.",
        ("account",),
        "Cosmos DB account",
    ),
    "bigquery": ("The Google Cloud project the settings name.", ("catalog",), "BigQuery project"),
    "snowflake": ("The Snowflake account the settings name.", ("endpoint",), "Snowflake account"),
    "servicenow": (
        "The ServiceNow instance the settings name.",
        ("hostname",),
        "ServiceNow instance",
    ),
    "oracle_fusion": (
        "The Oracle Fusion instance the settings name.",
        ("hostname",),
        "Oracle Fusion instance",
    ),
    "workday": ("The Workday tenant the settings name.", ("hostname", "tenant"), "Workday tenant"),
    "sap_s4hana": ("The SAP system the settings name.", ("system",), "SAP system"),
    "netsuite": ("The NetSuite account the settings name.", ("account",), "NetSuite account"),
    "erpnext": ("The ERPNext site the settings name.", ("site_url",), "ERPNext site"),
    "sysml_v2": ("The SysML v2 server the settings name.", ("base_url",), "SysML v2 server"),
    "http_dataset": ("The server the dataset address names.", ("dataset_url",), "Dataset server"),
    "meta_ads": (
        "The Meta Ad Account ID the settings name.",
        ("ad_account_id",),
        "Meta Ad Account",
    ),
    "whatsapp": (
        "The WhatsApp business account the settings name.",
        ("business_account_id",),
        "WhatsApp business account",
    ),
    "wix": (
        "The Wix Site ID the settings name.",
        ("site_id",),
        "Wix site",
    ),
}
