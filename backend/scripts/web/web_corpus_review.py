"""Export, import, and evaluate web-corpus classifier review samples."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

from sqlmodel import Session, create_engine

from backend.config import settings
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.web_corpus.review import (
    ReviewExportConfig,
    evaluate_classification_reviews,
    export_classification_review_sample,
    import_classification_reviews,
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

    export = subparsers.add_parser("export", help="Write review sample JSONL.")
    export.add_argument("--corpus-id", type=_parse_uuid, required=True)
    export.add_argument("--output", type=Path, required=True)
    export.add_argument("--vertical")
    export.add_argument("--classifier-key")
    export.add_argument("--classifier-version")
    export.add_argument("--limit", type=int, default=200)
    export.add_argument("--all-classifications", action="store_true")
    export.add_argument("--random-sample", action="store_true")
    export.add_argument(
        "--sample-strategy",
        choices=("lowest_confidence", "random", "action_stratified"),
        default="lowest_confidence",
    )

    import_cmd = subparsers.add_parser("import", help="Import reviewed JSONL.")
    import_cmd.add_argument("--input", type=Path, required=True)

    evaluate = subparsers.add_parser("evaluate", help="Print review metrics.")
    evaluate.add_argument("--corpus-id", type=_parse_uuid, required=True)
    evaluate.add_argument("--vertical")
    evaluate.add_argument("--classifier-key")
    evaluate.add_argument("--classifier-version")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(list(argv or sys.argv[1:]))
    with Session(_engine()) as session:
        if args.command == "export":
            export_result = export_classification_review_sample(
                session=session,
                storage=get_object_storage(),
                config=ReviewExportConfig(
                    corpus_id=args.corpus_id,
                    output_path=args.output,
                    vertical=args.vertical,
                    classifier_key=args.classifier_key,
                    classifier_version=args.classifier_version,
                    limit=args.limit,
                    sampled_only=not args.all_classifications,
                    random_sample=args.random_sample,
                    sample_strategy=args.sample_strategy,
                ),
            )
            payload = {
                "output_path": str(export_result.output_path),
                "exported_count": export_result.exported_count,
            }
        elif args.command == "import":
            import_result = import_classification_reviews(session=session, input_path=args.input)
            session.commit()
            payload = {
                "reviewed_count": import_result.reviewed_count,
                "missing_count": import_result.missing_count,
            }
        else:
            payload = evaluate_classification_reviews(
                session=session,
                corpus_id=args.corpus_id,
                vertical=args.vertical,
                classifier_key=args.classifier_key,
                classifier_version=args.classifier_version,
            ).as_dict()
    print(json.dumps(payload, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
