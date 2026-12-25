"""Container-scoped storage clients for Cosmos DB for NoSQL and DynamoDB."""

import base64
import json
import re
from contextlib import closing, contextmanager

from backend.core.connectors.sources.manufacturing_api import required_text

LABELS = {"cosmos_db": "Azure Cosmos DB for NoSQL", "dynamodb": "Amazon DynamoDB"}


def location(provider, config):
    name = required_text(config, "collection")
    if provider == "cosmos_db":
        account = required_text(config, "account")
        if not re.fullmatch(r"[a-z0-9-]{3,44}", account):
            raise ValueError("Provide the Cosmos DB account name.")
        database = required_text(config, "database")
        if any(c in database + name for c in "/\\?#"):
            raise ValueError("Provide a Cosmos database and container name.")
        return account, database, name
    region = required_text(config, "region")
    if not re.fullmatch(r"[a-z]{2}(?:-[a-z0-9]+)+-[0-9]+", region) or not re.fullmatch(
        r"[a-zA-Z0-9_.-]{3,255}", name
    ):
        raise ValueError("Provide an AWS region and DynamoDB table name.")
    return region, name


@contextmanager
def collection_client(provider, config, secrets):
    scope = location(provider, config)
    if provider == "cosmos_db":
        from azure.cosmos import CosmosClient

        account, database, name = scope
        with CosmosClient(
            f"https://{account}.documents.azure.com:443/",
            credential=required_text(secrets, "account_key"),
        ) as client:
            yield client.get_database_client(database).get_container_client(name)
    else:
        import boto3
        from botocore.config import Config

        with closing(
            boto3.client(
                "dynamodb",
                region_name=scope[0],
                aws_access_key_id=required_text(secrets, "access_key_id"),
                aws_secret_access_key=required_text(secrets, "secret_access_key"),
                aws_session_token=secrets.get("session_token"),
                config=Config(
                    connect_timeout=10,
                    read_timeout=60,
                    retries={"total_max_attempts": 1},
                    ignore_configured_endpoint_urls=True,
                ),
            )
        ) as client:
            yield client


def wire_values(value):
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, list):
        return [wire_values(v) for v in value]
    if isinstance(value, dict):
        return {k: wire_values(v) for k, v in value.items()}
    return value


def scan_pages(provider, config, secrets, limit=None):
    with collection_client(provider, config, secrets) as client:
        if provider == "cosmos_db":
            query = f"SELECT TOP {int(limit)} * FROM c" if limit is not None else "SELECT * FROM c"
            for page in client.query_items(
                query=query, enable_cross_partition_query=True, max_item_count=limit or 100
            ).by_page():
                yield [{"id": doc["_rid"], "document": doc} for doc in page]
            return
        table = config["collection"]
        keys = [
            key["AttributeName"]
            for key in client.describe_table(TableName=table)["Table"]["KeySchema"]
        ]
        params = {"TableName": table, "Limit": limit or 100}
        while True:
            result = client.scan(**params)
            rows = []
            for item in result["Items"]:
                item = wire_values(item)
                key = json.dumps({k: item[k] for k in keys}, sort_keys=True, ensure_ascii=False)
                rows.append({"id": key, "document": item})
            yield rows
            cursor = result.get("LastEvaluatedKey")
            if not cursor or limit is not None:
                return
            if params.get("ExclusiveStartKey") == cursor:
                raise ValueError("DynamoDB returned a repeated scan cursor.")
            params["ExclusiveStartKey"] = cursor
