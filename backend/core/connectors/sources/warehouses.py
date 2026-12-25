"""Read one configured Snowflake or Databricks table as keyed, paged rows."""

from contextlib import contextmanager

from backend.core.connectors.providers import cloud_database
from backend.core.connectors.providers.rest_tables import KeyedTableSync
from backend.core.connectors.providers.warehouse import (
    PROVIDERS,
    cell,
    identifier,
    relation,
    validate_endpoint,
    warehouse_cursor,
)
from backend.core.connectors.sources.paged_database import PagedDatabaseSource
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec


class WarehouseSource(PagedDatabaseSource):
    SCOPE_FIELDS = ["endpoint", "warehouse", "catalog", "schema", "table", "key_column"]

    def __init__(self, credentials, config):
        super().__init__(credentials, config)
        self.stream_name = config["table"]
        validate_endpoint(self.connector_type, config)
        self.table = relation(self.connector_type, config)
        self.key = identifier(self.connector_type, config.get("key_column"))
        self.sync = KeyedTableSync(
            self.connector_type, PROVIDERS[self.connector_type], key_column=config["key_column"]
        )

    @contextmanager
    def _query(self, limit):
        with warehouse_cursor(
            self.connector_type, self.config, self.credentials, stream=limit is None
        ) as cursor:
            prefix, suffix = "", ""
            if limit is not None:
                if self.connector_type == "azure_sql":
                    prefix = f"TOP ({limit}) "
                else:
                    suffix = f" LIMIT {limit}"
            cursor.execute(f"SELECT {prefix}* FROM {self.table} ORDER BY {self.key}{suffix}")
            yield cursor

    def check_connection(self):
        try:
            with self._query(0):
                return True, None
        except Exception as exc:
            return (
                False,
                f"Warehouse check failed ({type(exc).__name__}). Verify SELECT access.",
            )

    def _batches(self, limit):
        with self._query(limit) as cursor:
            rows = cursor.fetchmany(256)
            columns = [col[0] for col in cursor.description]
            key = self.config["key_column"]
            if key not in columns or len(set(columns)) != len(columns):
                raise ValueError(
                    "The table must have distinct column names and the configured key."
                )
            previous = None
            while rows:
                batch = []
                for row in rows:
                    record = dict(zip(columns, (cell(v) for v in row), strict=True))
                    current = record[key]
                    if current is None or isinstance(current, (dict, list)) or current == previous:
                        raise ValueError(
                            "The configured row key must be scalar, non-null and unique."
                        )
                    previous = current
                    batch.append(record)
                yield batch
                rows = cursor.fetchmany(256)

    @classmethod
    def predict_table_names(cls, config):
        return [f"{PROVIDERS[cls.connector_type]} {config['table']}"] if config.get("table") else []

    @classmethod
    def spec(cls):
        snow = cls.connector_type == "snowflake"
        labels = {
            "endpoint": "Organization-account identifier" if snow else "Workspace server hostname",
            "warehouse": "Warehouse name" if snow else "SQL warehouse ID",
            "catalog": "Database" if snow else "Catalog",
            "schema": "Schema",
            "table": "Table",
            "key_column": "Unique row key column",
        }
        cloud = cls.connector_type in cloud_database.SUFFIXES
        secret = "password" if cloud else "access_token"
        secret_label = (
            "Database password"
            if cloud
            else ("OAuth access token" if snow else "Personal access token")
        )
        if cloud:
            labels.pop("warehouse")
            labels.update(
                endpoint="Managed database hostname", catalog="Database", username="Database user"
            )
            if cls.connector_type == "managed_mysql":
                labels.pop("schema")
        if cls.connector_type == "bigquery":
            labels.pop("endpoint")
            labels.pop("warehouse")
            labels.update(catalog="Google Cloud project ID", schema="Dataset")
            secret_label = "Google OAuth access token"
        properties = {k: {"type": "string", "title": v} for k, v in labels.items()}
        credentials = {
            secret: {
                "type": "string",
                "title": secret_label,
                "format": "password",
                SECRET_MARKER: True,
            }
        }
        if cloud:
            properties["port"] = {
                "type": "integer",
                "minimum": 1,
                "maximum": 65535,
                "default": cloud_database.PORTS[cls.connector_type],
            }
            credentials["ca_certificate"] = {
                "type": "string",
                "title": "Service CA certificate (PEM)",
                "format": "textarea",
                SECRET_MARKER: True,
            }
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name=PROVIDERS[cls.connector_type],
            documentation_url="https://cloud.google.com/bigquery/docs/parameterized-queries"
            if cls.connector_type == "bigquery"
            else cloud_database.DOCS[cls.connector_type]
            if cloud
            else "https://docs.snowflake.com/en/developer-guide/python-connector/python-connector-example"
            if snow
            else "https://docs.databricks.com/aws/en/dev-tools/python-sql-connector",
            config_schema={
                "type": "object",
                "required": list(labels),
                "properties": properties,
            },
            credentials_schema={
                "type": "object",
                "required": [secret],
                "properties": credentials,
            },
            features={"supports_incremental": False, "trigger_modes": ["manual", "scheduled"]},
        )


@SourceRegistry.register
class SnowflakeSource(WarehouseSource):
    connector_type = "snowflake"


@SourceRegistry.register
class DatabricksSource(WarehouseSource):
    connector_type = "databricks"


@SourceRegistry.register
class RedshiftSource(WarehouseSource):
    connector_type = "redshift"
    SCOPE_FIELDS = ["endpoint", "port", "username", "catalog", "table", "key_column", "schema"]


@SourceRegistry.register
class AzureSqlSource(WarehouseSource):
    connector_type = "azure_sql"
    SCOPE_FIELDS = ["endpoint", "port", "username", "catalog", "table", "key_column", "schema"]


@SourceRegistry.register
class ManagedPostgresSource(WarehouseSource):
    connector_type = "managed_postgres"
    SCOPE_FIELDS = ["endpoint", "port", "username", "catalog", "table", "key_column", "schema"]


@SourceRegistry.register
class ManagedMysqlSource(WarehouseSource):
    connector_type = "managed_mysql"
    SCOPE_FIELDS = ["endpoint", "port", "username", "catalog", "table", "key_column"]


@SourceRegistry.register
class BigQuerySource(WarehouseSource):
    connector_type = "bigquery"
    SCOPE_FIELDS = ["catalog", "schema", "table", "key_column"]
