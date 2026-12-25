"""Document database scans retain complete items and composite identities."""

from backend.core.connectors.providers.document_databases import LABELS, location, scan_pages
from backend.core.connectors.providers.rest_tables import KeyedTableSync
from backend.core.connectors.sources.paged_database import PagedDatabaseSource
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec


class DocumentDatabaseSource(PagedDatabaseSource):
    def __init__(self, credentials, config):
        super().__init__(credentials, config)
        self.stream_name = config["collection"]
        location(self.connector_type, config)
        self.sync = KeyedTableSync(self.connector_type, LABELS[self.connector_type])

    def _batches(self, limit):
        return scan_pages(self.connector_type, self.config, self.credentials, limit)

    def check_connection(self):
        pages = self._batches(1)
        try:
            next(pages, None)
            return True, None
        except Exception as exc:
            return False, f"Cannot read the selected collection ({type(exc).__name__})."
        finally:
            pages.close()

    @classmethod
    def predict_table_names(cls, config):
        return (
            [f"{LABELS[cls.connector_type]} {config['collection']}"]
            if config.get("collection")
            else []
        )

    @classmethod
    def spec(cls):
        azure = cls.connector_type == "cosmos_db"
        fields = (
            {"account": "Account name", "database": "Database", "collection": "Container"}
            if azure
            else {"region": "AWS region", "collection": "Table"}
        )
        secrets = (
            {"account_key": "Cosmos DB account key"}
            if azure
            else {
                "access_key_id": "Access key ID",
                "secret_access_key": "Secret access key",
                "session_token": "Temporary session token",
            }
        )
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name=LABELS[cls.connector_type],
            documentation_url="https://learn.microsoft.com/en-us/azure/cosmos-db/nosql/"
            if azure
            else "https://docs.aws.amazon.com/amazondynamodb/latest/APIReference/API_Scan.html",
            config_schema={
                "type": "object",
                "required": list(fields),
                "properties": {k: {"type": "string", "title": v} for k, v in fields.items()},
            },
            credentials_schema={
                "type": "object",
                "required": [k for k in secrets if k != "session_token"],
                "properties": {
                    k: {"type": "string", "title": v, "format": "password", SECRET_MARKER: True}
                    for k, v in secrets.items()
                },
            },
            features={"supports_incremental": False, "trigger_modes": ["manual", "scheduled"]},
        )


@SourceRegistry.register
class CosmosSource(DocumentDatabaseSource):
    connector_type = "cosmos_db"
    SCOPE_FIELDS = ["account", "database", "collection"]


@SourceRegistry.register
class DynamoSource(DocumentDatabaseSource):
    connector_type = "dynamodb"
    SCOPE_FIELDS = ["region", "collection"]
