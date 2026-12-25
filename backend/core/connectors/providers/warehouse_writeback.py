"""Insert one reviewed row in the table named by a warehouse connection."""

from backend.core.connectors.providers import cloud_database
from backend.core.connectors.providers.warehouse import (
    PROVIDERS,
    identifier,
    relation,
    validate_endpoint,
    warehouse_cursor,
)
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteField,
    WriteRecordType,
    register_writer,
)
from backend.core.connectors.writers.connection import write_connection


class WarehouseWriter:
    requires_dispatch_fence = True
    record_types = (
        WriteRecordType(
            "Row",
            ("create",),
            ("table", "key"),
            fields=(
                WriteField(
                    "values",
                    "Column names and their scalar values.",
                    kind="mapping",
                    required_for=("create",),
                ),
            ),
        ),
    )

    def __init__(self, provider):
        self.connector_type = provider

    def validate(self, record_type, operation, record):
        values = record.get("values")
        if set(record) != {"values"} or not isinstance(values, dict) or not values:
            raise ConnectorWriteError("Provide the column values for one row.")
        for name, value in values.items():
            try:
                identifier(self.connector_type, name)
            except ValueError as exc:
                raise ConnectorWriteError(str(exc)) from exc
            if value is not None and not isinstance(value, (bool, int, float, str)):
                raise ConnectorWriteError("Warehouse writes accept scalar column values.")

    def receipt_key(self, *, record_type, operation, record, target_key, request_key):
        return request_key

    def _connection(self, context):
        return write_connection(context, self.connector_type, f"{self.connector_type}.Row.create")

    def account_identity(self, context):
        config = self._connection(context).config
        endpoint = validate_endpoint(self.connector_type, config)
        return repr(
            (
                self.connector_type,
                endpoint,
                config.get("port"),
                config["catalog"],
                relation(self.connector_type, config),
            )
        )

    def write(self, context, *, record_type, operation, record, request_id):
        conn = self._connection(context)
        values = record["values"]
        key = values.get(conn.config["key_column"])
        if key is None:
            raise ConnectorWriteError(
                "Provide the configured row key.", provider_details={"definitely_not_sent": True}
            )
        table = relation(self.connector_type, conn.config)
        columns = ", ".join(identifier(self.connector_type, k) for k in values)
        marker = "%s" if self.connector_type in {*cloud_database.SUFFIXES, "bigquery"} else "?"
        if marker == "%s":
            table_sql, columns = table.replace("%", "%%"), columns.replace("%", "%%")
        else:
            table_sql = table
        parameters = ", ".join("NULL" if v is None else marker for v in values.values())
        with warehouse_cursor(self.connector_type, conn.config, conn.secrets) as cursor:
            if context.before_write:
                context.before_write()
            try:
                cursor.execute(
                    f"INSERT INTO {table_sql} ({columns}) VALUES ({parameters})",
                    tuple(v for v in values.values() if v is not None),
                )
            except Exception as exc:
                raise ConnectorWriteError(
                    f"{PROVIDERS[self.connector_type]} insert unconfirmed ({type(exc).__name__})."
                ) from exc
        return {"table": table, "key": key}


for _provider in PROVIDERS:
    register_writer(WarehouseWriter(_provider))
