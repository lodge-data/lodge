"""Classify fetched web corpus pages into vertical product actions."""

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
    classification_config_from_profile,
    get_campaign_profile,
)
from backend.modules.web_corpus.classifier import (
    WebCorpusClassificationConfig,
    sync_corpus_classifications,
)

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
    parser.add_argument("--run-id", type=_parse_uuid)
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--profile-id", type=_parse_uuid)
    profile.add_argument("--profile-name")
    parser.add_argument("--limit", type=int, default=1_000)
    parser.add_argument("--vertical", default="general")
    parser.add_argument("--min-quality-score", type=float, default=0.0)
    parser.add_argument("--document-threshold", type=float, default=0.58)
    parser.add_argument("--table-threshold", type=float, default=0.62)
    parser.add_argument("--noise-threshold", type=float, default=0.70)
    parser.add_argument("--min-action-relevance", type=float, default=0.35)
    parser.add_argument("--random-sample", action="store_true")
    parser.add_argument("--review-sample-rate", type=float, default=0.10)
    parser.add_argument("--force-refresh", action="store_true")
    parser.add_argument(
        "--quality-term",
        action="append",
        help="Vertical relevance term from the campaign profile. May repeat.",
    )
    parser.add_argument(
        "--negative-term",
        action="append",
        help="Campaign-specific low-value/noise term. May repeat.",
    )
    parser.add_argument(
        "--label-term",
        action="append",
        metavar="LABEL=TERM",
        help="Campaign label term in LABEL=TERM format. May repeat.",
    )
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args(argv)


def _label_terms(values: list[str] | None) -> dict[str, tuple[str, ...]]:
    grouped: dict[str, list[str]] = {}
    for value in values or []:
        if "=" not in value:
            raise argparse.ArgumentTypeError("--label-term must be LABEL=TERM")
        label, term = value.split("=", 1)
        label = " ".join(label.lower().split())
        term = term.strip()
        if not label or not term:
            raise argparse.ArgumentTypeError("--label-term must be LABEL=TERM")
        grouped.setdefault(label, []).append(term)
    return {label: tuple(terms) for label, terms in grouped.items()}


def _config_from_args(args: argparse.Namespace, session: Session) -> WebCorpusClassificationConfig:
    if args.profile_id or args.profile_name:
        if args.quality_term or args.negative_term or args.label_term:
            raise SystemExit("profile-based classification cannot be mixed with term flags")
        profile = get_campaign_profile(
            session=session,
            corpus_id=args.corpus_id,
            profile_id=args.profile_id,
            name=args.profile_name,
        )
        return classification_config_from_profile(
            profile,
            limit=args.limit,
            run_id=args.run_id,
            random_sample=args.random_sample,
            force_refresh=args.force_refresh,
        )
    return WebCorpusClassificationConfig(
        vertical=args.vertical,
        limit=args.limit,
        run_id=args.run_id,
        focus_terms=tuple(args.quality_term or ()),
        negative_terms=tuple(args.negative_term or ()),
        label_terms=_label_terms(args.label_term),
        min_quality_score=args.min_quality_score,
        document_threshold=args.document_threshold,
        table_threshold=args.table_threshold,
        noise_threshold=args.noise_threshold,
        min_action_relevance=args.min_action_relevance,
        random_sample=args.random_sample,
        review_sample_rate=args.review_sample_rate,
        force_refresh=args.force_refresh,
    )


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(list(argv or sys.argv[1:]))
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO))
    with Session(_engine()) as session:
        config = _config_from_args(args, session)
        result = sync_corpus_classifications(
            session=session,
            storage=get_object_storage(),
            corpus_id=args.corpus_id,
            config=config,
        )
    print(json.dumps(result.__dict__, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
