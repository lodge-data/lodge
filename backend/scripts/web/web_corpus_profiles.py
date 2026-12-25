"""Manage private web-corpus campaign profiles."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

from sqlmodel import Session, create_engine, select

from backend.config import settings
from backend.models.web_corpus.campaigns import WebCorpusCampaignProfile
from backend.modules.web_corpus.campaign_profile import (
    load_campaign_profile_payload,
    profile_payload,
    upsert_campaign_profile,
)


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
    subparsers = parser.add_subparsers(dest="command", required=True)

    upsert = subparsers.add_parser("upsert", help="Create or update a campaign profile.")
    upsert.add_argument("--corpus-id", type=_parse_uuid, required=True)
    upsert.add_argument("--profile-file", type=Path, required=True)

    show = subparsers.add_parser("show", help="Print one campaign profile as JSON.")
    show.add_argument("--corpus-id", type=_parse_uuid, required=True)
    target = show.add_mutually_exclusive_group(required=True)
    target.add_argument("--profile-id", type=_parse_uuid)
    target.add_argument("--name")

    list_cmd = subparsers.add_parser("list", help="List profiles for a corpus.")
    list_cmd.add_argument("--corpus-id", type=_parse_uuid, required=True)
    return parser.parse_args(argv)


def _show_profile(profile: WebCorpusCampaignProfile) -> dict[str, object]:
    return {
        "id": str(profile.id),
        "corpus_id": str(profile.corpus_id),
        "project_id": str(profile.project_id),
        "profile_hash": profile.profile_hash,
        **profile_payload(profile),
    }


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(list(argv or sys.argv[1:]))
    with Session(_engine()) as session:
        if args.command == "upsert":
            result = upsert_campaign_profile(
                session=session,
                corpus_id=args.corpus_id,
                payload=load_campaign_profile_payload(args.profile_file),
            )
            session.commit()
            session.refresh(result.profile)
            payload = {
                "created": result.created,
                "profile": _show_profile(result.profile),
            }
        elif args.command == "show":
            statement = select(WebCorpusCampaignProfile).where(
                WebCorpusCampaignProfile.corpus_id == args.corpus_id
            )
            if args.profile_id:
                statement = statement.where(WebCorpusCampaignProfile.id == args.profile_id)
            else:
                statement = statement.where(WebCorpusCampaignProfile.name == args.name)
            profile = session.scalars(statement).first()
            if profile is None:
                raise SystemExit("campaign profile not found")
            payload = _show_profile(profile)
        else:
            profiles = session.scalars(
                select(WebCorpusCampaignProfile)
                .where(WebCorpusCampaignProfile.corpus_id == args.corpus_id)
                .order_by(WebCorpusCampaignProfile.name)
            ).all()
            payload = {"profiles": [_show_profile(profile) for profile in profiles]}
    print(json.dumps(payload, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
