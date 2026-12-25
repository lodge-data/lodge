from contextlib import contextmanager
from unittest.mock import Mock

import pytest

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.writers import get_writer
from backend.core.connectors.writers.connection import WriteConnection


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "endpoint", "table", "pk", "label", "markers"),
    [
        (
            "databricks",
            "workspace.cloud.databricks.com",
            "`sales`.`ops`.`orders`",
            "`pk`",
            "`label`",
            "?, ?",
        ),
        ("snowflake", "company-account", '"sales"."ops"."orders"', '"pk"', '"label"', "?, ?"),
        ("bigquery", "", "`sales.ops.orders`", "`pk`", "`label`", "%s, %s"),
        (
            "managed_postgres",
            "instance.rds.amazonaws.com",
            '"ops"."orders"',
            '"pk"',
            '"label"',
            "%s, %s",
        ),
        (
            "redshift",
            "cluster.redshift.amazonaws.com",
            '"ops"."orders"',
            '"pk"',
            '"label"',
            "%s, %s",
        ),
        (
            "managed_mysql",
            "instance.mysql.database.azure.com",
            "`sales`.`orders`",
            "`pk`",
            "`label`",
            "%s, %s",
        ),
        (
            "azure_sql",
            "instance.database.windows.net",
            "[ops].[orders]",
            "[pk]",
            "[label]",
            "%s, %s",
        ),
    ],
)
async def test_read_and_write_bound_warehouse_table(
    monkeypatch, write_context, provider, endpoint, table, pk, label, markers
):
    config = {
        "endpoint": endpoint,
        "catalog": "sales",
        "schema": "ops",
        "table": "orders",
        "warehouse": "123",
        "key_column": "pk",
    }
    secrets = {"access_token": "unit-test"}
    cursor = Mock()
    cursor.description = [("pk",), ("label",)]
    cursor.fetchmany.side_effect = [[(1, "O'Reilly")], []]

    @contextmanager
    def session(*args, **kwargs):
        assert args == (provider, config, secrets)
        yield cursor

    monkeypatch.setattr("backend.core.connectors.sources.warehouses.warehouse_cursor", session)
    source = SourceRegistry.get(provider)(secrets, config)
    pages = [p async for p in source._pages("orders")]
    assert pages == [[{"pk": 1, "label": "O'Reilly"}]]
    cursor.execute.assert_called_once_with(f"SELECT * FROM {table} ORDER BY {pk}")
    monkeypatch.setattr(
        "backend.core.connectors.providers.warehouse_writeback.warehouse_cursor", session
    )
    grant = Mock(return_value=WriteConnection(config, secrets, False))
    monkeypatch.setattr(
        "backend.core.connectors.providers.warehouse_writeback.write_connection", grant
    )
    writer = get_writer(provider)
    record = {"values": {"pk": 2, "label": "O'Reilly"}}
    writer.validate("Row", "create", record)
    assert writer.write(
        write_context, record_type="Row", operation="create", record=record, request_id="r"
    ) == {"table": table, "key": 2}
    cursor.execute.assert_called_with(
        f"INSERT INTO {table} ({pk}, {label}) VALUES ({markers})",
        (2, "O'Reilly"),
    )
    grant.assert_called_once_with(write_context, provider, f"{provider}.Row.create")
    write_context.before_write.assert_called_once()


def test_self_hosted_postgres_pins_the_verified_address(monkeypatch):
    from backend.core.connectors.providers.cloud_database import connect
    from backend.core.connectors.providers.warehouse import validate_endpoint

    config = {"endpoint": "warehouse.example.org", "catalog": "db", "username": "reader"}
    secrets = {"password": "test"}
    endpoint = validate_endpoint("managed_postgres", config)
    dial = Mock()
    monkeypatch.setattr("psycopg2.connect", dial)
    for address in ("127.0.0.1", "100.64.0.1"):
        monkeypatch.setattr("lodge_egress.resolve_addresses", lambda host: [address])
        with pytest.raises(ValueError, match="publicly reachable"):
            connect("managed_postgres", config, secrets, endpoint, "ca.pem")
    dial.assert_not_called()
    monkeypatch.setattr("lodge_egress.resolve_addresses", lambda host: ["8.8.8.8"])
    connect("managed_postgres", config, secrets, endpoint, "ca.pem")
    assert dial.call_args.kwargs["host"] == endpoint
    assert dial.call_args.kwargs["hostaddr"] == "8.8.8.8"
    assert dial.call_args.kwargs["sslmode"] == "verify-full"
