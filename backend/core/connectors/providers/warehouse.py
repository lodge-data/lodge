"""Native SQL sessions confined to a configured warehouse and qualified table."""

import base64
import re
from contextlib import closing, contextmanager
from datetime import date, time
from decimal import Decimal
from uuid import UUID

from backend.core.connectors.providers import cloud_database
from backend.core.connectors.sources.manufacturing_api import required_text

PROVIDERS = {
    "bigquery": "Google BigQuery",
    "snowflake": "Snowflake",
    "databricks": "Databricks SQL",
    "redshift": "Amazon Redshift",
    "azure_sql": "Azure SQL Database",
    "managed_postgres": "PostgreSQL",
    "managed_mysql": "Managed MySQL",
}


def identifier(provider, name):
    if not isinstance(name, str) or not name or any(ord(c) < 32 for c in name):
        raise ValueError("Provide a nonempty database identifier without control characters.")
    if provider == "bigquery":
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise ValueError(
                "Use a BigQuery name containing letters, numbers, underscores or hyphens."
            )
        return chr(96) + name + chr(96)
    if provider == "azure_sql":
        return "[" + name.replace("]", "]]") + "]"
    quote = '"' if provider not in {"databricks", "managed_mysql"} else chr(96)
    return quote + name.replace(quote, quote * 2) + quote


def relation(provider, config):
    parts = ("catalog", "schema", "table")
    if provider in cloud_database.SUFFIXES:
        parts = ("catalog", "table") if provider == "managed_mysql" else ("schema", "table")
    names = [identifier(provider, config.get(k)) for k in parts]
    if provider == "bigquery":
        return chr(96) + ".".join(name[1:-1] for name in names) + chr(96)
    return ".".join(names)


def validate_endpoint(provider, config):
    if provider == "bigquery":
        return required_text(config, "catalog")
    value = required_text(config, "endpoint")
    if provider in cloud_database.SUFFIXES:
        if not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", value) or (
            provider != "managed_postgres" and not value.endswith(cloud_database.SUFFIXES[provider])
        ):
            raise ValueError("Use a managed database hostname for the selected service.")
        return value
    if provider == "snowflake":
        if not re.fullmatch(r"[a-zA-Z0-9_]+(?:-[a-zA-Z0-9_]+)+", value):
            raise ValueError("Provide the Snowflake organization-account identifier.")
    elif not re.fullmatch(
        r"(?:[a-z0-9-]+\.)+(?:cloud\.databricks\.com|azuredatabricks\.net|gcp\.databricks\.com)",
        value,
    ):
        raise ValueError("Provide the Databricks workspace server hostname.")
    if provider == "databricks" and not re.fullmatch(
        r"[a-zA-Z0-9]+", required_text(config, "warehouse")
    ):
        raise ValueError("Provide the SQL warehouse ID from Connection Details.")
    return value


@contextmanager
def warehouse_cursor(provider, config, secrets, *, stream=False):
    endpoint = validate_endpoint(provider, config)
    if provider in cloud_database.SUFFIXES:
        with (
            cloud_database.trusted_roots(secrets) as ca,
            closing(cloud_database.connect(provider, config, secrets, endpoint, ca)) as conn,
            closing(cloud_database.cursor(conn, provider, stream)) as cursor,
        ):
            yield cursor
        return
    token = required_text(secrets, "access_token")
    if provider == "bigquery":
        from google.cloud import bigquery
        from google.cloud.bigquery import dbapi
        from google.oauth2.credentials import Credentials

        with (
            closing(
                bigquery.Client(
                    project=endpoint,
                    credentials=Credentials(token),
                    default_query_job_config=bigquery.QueryJobConfig(job_timeout_ms=60000),
                )
            ) as client,
            closing(dbapi.Connection(client=client, prefer_bqstorage_client=False)) as connection,
            closing(connection.cursor()) as cursor,
        ):
            yield cursor
        return
    warehouse = required_text(config, "warehouse")
    if provider == "snowflake":
        from snowflake import connector

        conn = connector.connect(
            account=endpoint,
            authenticator="oauth",
            token=token,
            warehouse=warehouse,
            paramstyle="qmark",
            login_timeout=15,
            network_timeout=60,
            session_parameters={"STATEMENT_TIMEOUT_IN_SECONDS": 60},
            autocommit=True,
        )
    else:
        from databricks import sql

        conn = sql.connect(
            server_hostname=endpoint,
            http_path="/sql/1.0/warehouses/" + warehouse,
            access_token=token,
            _socket_timeout=60,
        )
    with closing(conn), closing(conn.cursor()) as cursor:
        yield cursor


def cell(value):
    if isinstance(value, (Decimal, UUID)):
        return str(value)
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"base64": base64.b64encode(value).decode("ascii")}
    if isinstance(value, dict):
        return {k: cell(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [cell(v) for v in value]
    return value
