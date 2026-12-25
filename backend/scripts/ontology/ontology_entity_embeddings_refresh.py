"""Refresh entity embeddings for ANN candidate blocking.

Renders each active entity of the given type, embeds changed renderings
through any OpenAI-compatible embeddings endpoint (the in-house encoder
served via vLLM, OpenAI itself, or a gateway), and upserts into
``entity_embeddings`` under the given model version. Idempotent: rows
whose rendered text is unchanged are skipped.

Example (in-house encoder behind vLLM):
    python -m backend.scripts.ontology.ontology_entity_embeddings_refresh \
        --project-id <uuid> --entity-type person \
        --model-version encoder-v1 --model encoder-v1 \
        --base-url http://127.0.0.1:8000/v1 --api-key-env VLLM_API_KEY

Example (local model directory, no server -- the Apple Silicon path,
since vLLM requires CUDA; run with training/requirements.txt):
    python -m backend.scripts.ontology.ontology_entity_embeddings_refresh \
        --project-id <uuid> --entity-type person \
        --model-version encoder-v1 --provider local \
        --model ~/models/encoder-v1
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.identity_resolution.candidates.embedding_blocking import (
    refresh_entity_embeddings,
)
from backend.modules.ontology.identity_resolution.candidates.entity_embedder import (
    build_entity_embedder,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    # One shared embedder factory for the script and the resolution preflight
    # (and the async worker that will follow) -- no train/serve skew between them.
    embed_texts = build_entity_embedder(
        provider=args.provider,
        model=args.model,
        base_url=args.base_url,
        api_key_env=args.api_key_env,
    )

    engine = create_ontology_cli_engine()
    with Session(engine) as session:
        # Embeddings must carry the project's tenant: blocking scopes by
        # tenant, so NULL-tenant rows are invisible to tenant-scoped runs.
        tenant_id = session.execute(
            text("SELECT tenant_id FROM projects WHERE id = :p"),
            {"p": args.project_id},
        ).scalar()
        stats = refresh_entity_embeddings(
            session,
            embed_texts,
            tenant_id=tenant_id,
            project_id=args.project_id,
            entity_type_name=args.entity_type,
            model_version=args.model_version,
            commit_per_batch=True,
        )
        session.commit()
    print(json.dumps(stats))
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=uuid.UUID, required=True)
    parser.add_argument("--entity-type", required=True)
    parser.add_argument("--model-version", required=True)
    parser.add_argument("--provider", default="openai")
    parser.add_argument("--model", required=True)
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
