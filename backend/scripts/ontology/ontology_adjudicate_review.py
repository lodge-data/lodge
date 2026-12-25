"""Adjudicate review-band resolution candidates with an LLM.

Attaches categorical verdicts (merge / distinct / unsure) and rationales
to unadjudicated review candidates so operators see an explained,
ranked queue. Verdicts never merge anything by themselves.

Example:
    python -m backend.scripts.ontology.ontology_adjudicate_review \
        --project-id <uuid> --provider chatgpt-codex --model gpt-5.5 \
        --limit 100
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid

from sqlmodel import Session

from backend.modules.ontology.identity_resolution.adjudication import (
    adjudicate_review_candidates,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine
from backend.scripts.ontology.ontology_llm_provider_cli import (
    add_provider_args,
    make_chat_client,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument("--run-id", type=uuid.UUID, default=None)
    parser.add_argument("--limit", type=int, default=50)
    add_provider_args(parser)
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    client = make_chat_client(args)
    engine = create_ontology_cli_engine()
    with Session(engine) as session:
        stats = adjudicate_review_candidates(
            session,
            client,
            model=args.model,
            provider=args.provider,
            project_id=args.project_id,
            run_id=args.run_id,
            limit=args.limit,
            commit_every=10,
        )
        session.commit()
    print(json.dumps(stats))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
