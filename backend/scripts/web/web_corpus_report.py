"""Print operational metrics for a web corpus or campaign profile."""

from __future__ import annotations

import argparse
import json
import sys
import uuid

from sqlmodel import Session, create_engine

from backend.config import settings
from backend.modules.web_corpus.campaign_profile import get_campaign_profile
from backend.modules.web_corpus.reporting import build_web_corpus_report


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
    parser.add_argument("--top-host-limit", type=int, default=20)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(list(argv or sys.argv[1:]))
    with Session(_engine()) as session:
        profile = None
        if args.profile_id or args.profile_name:
            profile = get_campaign_profile(
                session=session,
                corpus_id=args.corpus_id,
                profile_id=args.profile_id,
                name=args.profile_name,
            )
        report = build_web_corpus_report(
            session=session,
            corpus_id=args.corpus_id,
            profile=profile,
            top_host_limit=args.top_host_limit,
        )
    print(json.dumps(report.as_dict(), indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
