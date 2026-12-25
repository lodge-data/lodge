"""Verified TLS connections to managed SQL endpoints using database credentials."""

from contextlib import contextmanager
from ipaddress import ip_address
from tempfile import NamedTemporaryFile

import certifi

from backend.core.connectors.sources.manufacturing_api import required_text

# Only cloud service DNS names are accepted as destinations for the stored password.
SUFFIXES = {
    "azure_sql": (".database.windows.net",),
    "redshift": (".redshift.amazonaws.com", ".redshift-serverless.amazonaws.com"),
    "managed_postgres": (".rds.amazonaws.com", ".postgres.database.azure.com", ".sql.goog"),
    "managed_mysql": (".rds.amazonaws.com", ".mysql.database.azure.com", ".sql.goog"),
}
PORTS = {"azure_sql": 1433, "redshift": 5439, "managed_postgres": 5432, "managed_mysql": 3306}
DOCS = {
    "azure_sql": "https://learn.microsoft.com/en-us/azure/azure-sql/database/connect-query-content-reference-guide",
    "redshift": "https://docs.aws.amazon.com/redshift/latest/mgmt/connecting-ssl-support.html",
    "managed_postgres": "https://www.postgresql.org/docs/current/libpq-ssl.html",
    "managed_mysql": "https://dev.mysql.com/doc/refman/8.4/en/using-encrypted-connections.html",
}


@contextmanager
def trusted_roots(secrets):
    pem = secrets.get("ca_certificate")
    if not pem:
        yield certifi.where()
        return
    if not isinstance(pem, str) or "-----BEGIN CERTIFICATE-----" not in pem or "PRIVATE KEY" in pem:
        raise ValueError("Provide PEM root certificates for the database service.")
    with NamedTemporaryFile(suffix=".pem") as bundle:
        bundle.write(pem.encode("ascii"))
        bundle.flush()
        yield bundle.name


def connect(provider, config, secrets, endpoint, ca):
    database = required_text(config, "catalog")
    user = required_text(config, "username")
    password = required_text(secrets, "password")
    port = int(config.get("port") or PORTS[provider])
    if not 1 <= port <= 65535:
        raise ValueError("Provide a valid database port.")
    if provider == "azure_sql":
        import pytds

        return pytds.connect(
            server=endpoint,
            port=port,
            database=database,
            user=user,
            password=password,
            cafile=ca,
            validate_host=True,
            enc_login_only=False,
            login_timeout=15,
            timeout=60,
            autocommit=True,
        )
    if provider == "managed_mysql":
        import pymysql

        return pymysql.connect(
            host=endpoint,
            port=port,
            database=database,
            user=user,
            password=password,
            ssl_ca=ca,
            ssl_verify_cert=True,
            ssl_verify_identity=True,
            connect_timeout=15,
            read_timeout=60,
            write_timeout=60,
            autocommit=True,
            cursorclass=pymysql.cursors.SSCursor,
        )
    import psycopg2

    options = {}
    if provider == "managed_postgres":
        options["options"] = "-c statement_timeout=60000"
        if not endpoint.endswith(SUFFIXES[provider]):
            from lodge_egress import is_blocked_address, resolve_addresses

            addresses = resolve_addresses(endpoint)
            if not addresses or any(
                is_blocked_address(address) or not ip_address(address).is_global
                for address in addresses
            ):
                raise ValueError("Use a publicly reachable PostgreSQL endpoint.")
            # Connect to the checked address. libpq still verifies the named host.
            options["hostaddr"] = addresses[0]
    connection = psycopg2.connect(
        host=endpoint,
        port=port,
        dbname=database,
        user=user,
        password=password,
        sslmode="verify-full",
        sslrootcert=ca,
        **options,
        connect_timeout=15,
    )
    connection.autocommit = True
    return connection


def cursor(connection, provider, stream):
    if stream and provider in {"managed_postgres", "redshift"}:
        connection.autocommit = False
        return connection.cursor(name="lodge_source_rows")
    return connection.cursor()
