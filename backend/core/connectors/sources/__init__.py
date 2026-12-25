"""Connector source registry + concrete Source classes.

Every concrete Source module is imported eagerly here so its
`@SourceRegistry.register` side-effect runs before any consumer
looks up a source class. If you add a new source file, add an import
line to this module or the registry will not find your source at
runtime.

**Import rule for source modules** (read before writing a new one):
concrete source modules (`google_drive.py`, future `onedrive.py`,
`postgres.py`, etc.) MUST import from `.base` and `.registry`
directly — never from the `sources` package root. The package
`__init__` eagerly imports each source module, which means when a
source module runs its top-level imports, the package `__init__` is
still partially initialized, and any `from backend.core.connectors.sources
import X` will see a half-populated module. Importing from
`.base` / `.registry` avoids that because those submodules are
standalone (they don't touch the package `__init__`).
"""

# Side-effect imports: each module calls @SourceRegistry.register at
# class definition time. The `noqa: F401` suppressions keep ruff from
# flagging the unused names — they exist purely for their import side
# effects.
from backend.core.connectors.sources import (  # noqa: F401
    airtable,
    arxiv,
    asana,
    azure_blob,
    bluesky,
    clinicaltrials_gov,
    coinbase_market_data,
    coingecko,
    college_sports_data,
    courtlistener_recap,
    document_databases,
    docusign,
    dropbox_sign,
    epicor,
    erpnext,
    espn,
    firecrawl,
    fred,
    gdelt,
    github,
    gmail,
    google_calendar,
    google_directory,
    google_drive,
    hackernews,
    http_dataset,
    hubspot,
    hyperliquid_market_data,
    icloud_contacts,
    jira,
    lodge_project_assets,
    lodge_project_operations,
    machine_telemetry,
    meta_ads,
    netsuite,
    notion,
    nws,
    onedrive,
    openalex,
    openfda,
    oracle_fusion,
    paperless_parts,
    postgres,
    quickbooks,
    quo,
    reddit,
    rss_atom,
    s3,
    salesloft,
    sap_s4hana,
    sec_edgar,
    service_records,
    slack,
    sysml_v2,
    twilio,
    usgs_earthquakes,
    warehouses,
    web_pages,
    whatsapp,
    wikidata,
    wix,
    workday,
    yahoo_finance,
    yahoo_finance_live_market_data,
    zoominfo,
)
from backend.core.connectors.sources.base import (
    ConfigSpec,
    ConnectorError,
    ConnectorErrorKind,
    Source,
    Stream,
    StreamRecord,
    SyncMode,
)
from backend.core.connectors.sources.registry import (
    SourceRegistry,
    SourceRegistryError,
)

__all__ = [
    "ConfigSpec",
    "ConnectorError",
    "ConnectorErrorKind",
    "Source",
    "SourceRegistry",
    "SourceRegistryError",
    "Stream",
    "StreamRecord",
    "SyncMode",
]
