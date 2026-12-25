from backend.core.ops.external_data_plane import validate_external_environment


def _valid_environment() -> dict[str, str]:
    return {
        "LODGE_DATABASE_URL": "postgresql://user:pass@postgres.example:5432/lodge",
        "LODGE_PGVECTOR_CONNECTION_STRING": ("postgresql://user:pass@postgres.example:5432/lodge"),
        "LODGE_REDIS_URL": "rediss://redis.example:6380/0",
        "LODGE_OBJECT_STORAGE_BACKEND": "azure",
        "LODGE_OBJECT_STORAGE_AZURE_ACCOUNT_URL": ("https://examplestorage.blob.core.windows.net"),
        "LODGE_OBJECT_STORAGE_AZURE_CONTAINER": "objects",
        "LODGE_OPENSEARCH_ENABLED": "false",
    }


def test_validate_environment_accepts_external_azure_topology() -> None:
    assert validate_external_environment(_valid_environment()) == []


def test_validate_environment_rejects_local_heavy_services() -> None:
    environment = _valid_environment()
    environment.update(
        {
            "LODGE_DATABASE_URL": "postgresql://lodge:lodge@db:5432/lodge",
            "LODGE_PGVECTOR_CONNECTION_STRING": ("postgresql://lodge:lodge@localhost:5432/lodge"),
            "LODGE_REDIS_URL": "redis://redis:6379/0",
            "LODGE_OPENSEARCH_ENABLED": "true",
            "LODGE_OPENSEARCH_URL": "http://opensearch:9200",
        }
    )
    errors = validate_external_environment(environment)
    assert "LODGE_DATABASE_URL still points at local Compose infrastructure" in errors
    assert "LODGE_PGVECTOR_CONNECTION_STRING still points at local Compose infrastructure" in errors
    assert "LODGE_REDIS_URL still points at local Compose infrastructure" in errors
    assert "LODGE_OPENSEARCH_URL still points at local Compose infrastructure" in errors


def test_validate_environment_accepts_s3_and_requires_bucket() -> None:
    environment = _valid_environment()
    environment["LODGE_OBJECT_STORAGE_BACKEND"] = "s3"
    environment.pop("LODGE_OBJECT_STORAGE_AZURE_ACCOUNT_URL")
    environment.pop("LODGE_OBJECT_STORAGE_AZURE_CONTAINER")
    assert validate_external_environment(environment) == [
        "LODGE_OBJECT_STORAGE_S3_BUCKET is required"
    ]
    environment["LODGE_OBJECT_STORAGE_S3_BUCKET"] = "lodge-objects"
    assert validate_external_environment(environment) == []
