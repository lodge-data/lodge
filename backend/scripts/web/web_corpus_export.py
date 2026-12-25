"""Export a private web corpus snapshot as a ZIP archive."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
import zipfile
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text
from sqlmodel import Session

from backend.config import settings
from backend.models.web_corpus.campaigns import WebCorpusCampaignProfile
from backend.modules.web_corpus.campaign_profile import get_campaign_profile, profile_payload
from backend.modules.web_corpus.reporting import build_web_corpus_report

_TABLE_QUERIES = {
    "web_corpora": """
        select * from web_corpora where id = :corpus_id order by id
    """,
    "web_corpus_seeds": """
        select * from web_corpus_seeds where corpus_id = :corpus_id order by created_at, id
    """,
    "web_crawl_runs": """
        select * from web_crawl_runs where corpus_id = :corpus_id order by started_at, id
    """,
    "web_crawl_host_policies": """
        select * from web_crawl_host_policies where corpus_id = :corpus_id order by host, id
    """,
    "web_crawl_urls": """
        select * from web_crawl_urls where corpus_id = :corpus_id order by first_discovered_at, id
    """,
    "web_crawl_fetches": """
        select * from web_crawl_fetches where corpus_id = :corpus_id order by fetched_at, id
    """,
    "web_crawl_links": """
        select * from web_crawl_links where corpus_id = :corpus_id order by discovered_at, id
    """,
    "web_corpus_documents": """
        select * from web_corpus_documents where corpus_id = :corpus_id order by created_at, id
    """,
    "web_corpus_data_tables": """
        select * from web_corpus_data_tables where corpus_id = :corpus_id order by created_at, id
    """,
    "web_corpus_classifications": """
        select * from web_corpus_classifications
        where corpus_id = :corpus_id
        order by created_at, id
    """,
    "web_corpus_campaign_profiles": """
        select * from web_corpus_campaign_profiles
        where corpus_id = :corpus_id
        order by created_at, id
    """,
}

_BLOB_KEY_SQL = """
    select raw_blob_key as blob_key
    from web_crawl_fetches
    where corpus_id = :corpus_id and raw_blob_key is not null
    union
    select text_blob_key as blob_key
    from web_crawl_fetches
    where corpus_id = :corpus_id and text_blob_key is not null
    union
    select markdown_blob_key as blob_key
    from web_crawl_fetches
    where corpus_id = :corpus_id and markdown_blob_key is not null
    union
    select structured_blob_key as blob_key
    from web_crawl_fetches
    where corpus_id = :corpus_id and structured_blob_key is not null
    union
    select robots_blob_key as blob_key
    from web_crawl_host_policies
    where corpus_id = :corpus_id and robots_blob_key is not null
    order by blob_key
"""


def _engine():
    sync_url = settings.database_url.replace("+asyncpg", "")
    return create_engine(sync_url, pool_pre_ping=True)


def _parse_uuid(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _json_safe(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_json_safe(item) for item in value]
    return value


def _write_table(
    archive: zipfile.ZipFile,
    *,
    connection,
    corpus_id: uuid.UUID,
    table: str,
    query: str,
) -> int:
    count = 0
    with archive.open(f"tables/{table}.jsonl", "w") as handle:
        result = connection.execution_options(stream_results=True).execute(
            text(query),
            {"corpus_id": str(corpus_id)},
        )
        for row in result.mappings():
            payload = json.dumps(_json_safe(dict(row)), sort_keys=True, separators=(",", ":"))
            handle.write(payload.encode("utf-8"))
            handle.write(b"\n")
            count += 1
    return count


def _storage_root() -> Path:
    configured = settings.object_storage_local_root or settings.storage_root
    return Path(configured).expanduser().resolve()


def _write_blobs(
    archive: zipfile.ZipFile,
    *,
    connection,
    corpus_id: uuid.UUID,
    storage_root: Path,
) -> tuple[int, int]:
    written = 0
    missing = 0
    result = connection.execution_options(stream_results=True).execute(
        text(_BLOB_KEY_SQL),
        {"corpus_id": str(corpus_id)},
    )
    for row in result.mappings():
        blob_key = str(row["blob_key"])
        source = (storage_root / blob_key).resolve()
        try:
            source.relative_to(storage_root)
        except ValueError:
            missing += 1
            continue
        if not source.is_file():
            missing += 1
            continue
        archive.write(source, f"blobs/{blob_key}")
        written += 1
    return written, missing


def _package_metadata(
    session: Session,
    *,
    corpus_id: uuid.UUID,
    profile_id: uuid.UUID | None,
    profile_name: str | None,
) -> dict[str, Any]:
    profile: WebCorpusCampaignProfile | None = None
    if profile_id or profile_name:
        profile = get_campaign_profile(
            session=session,
            corpus_id=corpus_id,
            profile_id=profile_id,
            name=profile_name,
        )
    report = build_web_corpus_report(
        session=session,
        corpus_id=corpus_id,
        profile=profile,
    ).as_dict()
    profile_json = None
    if profile is not None:
        profile_json = {
            "id": str(profile.id),
            "profile_hash": profile.profile_hash,
            **profile_payload(profile),
        }
    return {"profile": profile_json, "report": report}


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus-id", type=_parse_uuid, required=True)
    parser.add_argument("--output", type=Path, required=True)
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--profile-id", type=_parse_uuid)
    profile.add_argument("--profile-name")
    parser.add_argument(
        "--metadata-only",
        action="store_true",
        help="Export table JSONL only; omit raw/text/robots blob files.",
    )
    parser.add_argument("--compression-level", type=int, default=6)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(list(argv or sys.argv[1:]))
    output = args.output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    manifest: dict[str, Any] = {
        "corpus_id": str(args.corpus_id),
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "format": "web_corpus_snapshot_zip_v1",
        "package": {
            "profile_included": bool(args.profile_id or args.profile_name),
            "report_included": True,
        },
        "tables": {},
        "blobs": {
            "included": not args.metadata_only,
            "written": 0,
            "missing": 0,
        },
    }
    storage_root = _storage_root()
    engine = _engine()
    with Session(engine) as session:
        package = _package_metadata(
            session,
            corpus_id=args.corpus_id,
            profile_id=args.profile_id,
            profile_name=args.profile_name,
        )
    with (
        engine.connect() as connection,
        zipfile.ZipFile(
            output,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=args.compression_level,
            allowZip64=True,
        ) as archive,
    ):
        for table, query in _TABLE_QUERIES.items():
            manifest["tables"][table] = _write_table(
                archive,
                connection=connection,
                corpus_id=args.corpus_id,
                table=table,
                query=query,
            )
        if not args.metadata_only:
            written, missing = _write_blobs(
                archive,
                connection=connection,
                corpus_id=args.corpus_id,
                storage_root=storage_root,
            )
            manifest["blobs"]["written"] = written
            manifest["blobs"]["missing"] = missing
            manifest["blobs"]["storage_root"] = str(storage_root)
        archive.writestr(
            "package/report.json",
            json.dumps(package["report"], indent=2, sort_keys=True, default=str),
        )
        if package["profile"] is not None:
            archive.writestr(
                "package/campaign_profile.json",
                json.dumps(package["profile"], indent=2, sort_keys=True, default=str),
            )
        archive.writestr(
            "manifest.json",
            json.dumps(manifest, indent=2, sort_keys=True),
        )
    manifest["archive"] = str(output)
    manifest["archive_size_bytes"] = output.stat().st_size
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
