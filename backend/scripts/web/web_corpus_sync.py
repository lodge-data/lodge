"""Sync high-quality web corpus fetches into Lodge Document assets."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import uuid

from sqlmodel import Session, create_engine

from backend.config import settings
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.web_corpus.campaign_profile import (
    document_sync_config_from_profile,
    get_campaign_profile,
)
from backend.modules.web_corpus.sync import WebCorpusSyncConfig, sync_corpus_documents

logger = logging.getLogger(__name__)


def _engine():
    sync_url = settings.database_url.replace("+asyncpg", "")
    return create_engine(sync_url, pool_pre_ping=True)


def _parse_uuid(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus-id", type=_parse_uuid, required=True)
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--profile-id", type=_parse_uuid)
    profile.add_argument("--profile-name")
    parser.add_argument("--limit", type=int, default=1_000)
    parser.add_argument("--min-quality-score", type=float, default=0.5)
    parser.add_argument("--run-id", type=_parse_uuid)
    parser.add_argument("--chunk-chars", type=int, default=6_000)
    parser.add_argument(
        "--quality-term",
        action="append",
        help="Optional topical term used when scoring pages missing stored quality.",
    )
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args(argv)


def _config_from_args(args: argparse.Namespace, session: Session) -> WebCorpusSyncConfig:
    if args.profile_id or args.profile_name:
        if args.quality_term:
            raise SystemExit("profile-based document sync cannot be mixed with quality-term flags")
        profile = get_campaign_profile(
            session=session,
            corpus_id=args.corpus_id,
            profile_id=args.profile_id,
            name=args.profile_name,
        )
        return document_sync_config_from_profile(
            profile,
            limit=args.limit,
            run_id=args.run_id,
        ).normalized()
    return WebCorpusSyncConfig(
        limit=args.limit,
        min_quality_score=args.min_quality_score,
        run_id=args.run_id,
        focus_terms=tuple(args.quality_term or ()),
        chunk_chars=args.chunk_chars,
    )


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(list(argv or sys.argv[1:]))
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO))
    with Session(_engine()) as session:
        config = _config_from_args(args, session)
        result = sync_corpus_documents(
            session=session,
            storage=get_object_storage(),
            corpus_id=args.corpus_id,
            config=config,
        )
        session.commit()
    print(json.dumps(result.__dict__, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
