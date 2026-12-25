"""Run controlled graph-search ablations against the seeded benchmark.

Unlike the live-agent runner, this script calls the search service
directly so ranking signals can be isolated. It can also add temporary
lexical distractor documents inside an uncommitted transaction to stress
whether graph structure helps as the corpus gets noisier.
"""

from __future__ import annotations

import argparse
import json
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from sqlmodel import Session, create_engine, select

from backend.config import settings
from backend.models.access.users import User
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.projects.projects import Project
from backend.modules.search.agent_search import (
    GraphAssetSearchHit,
    GraphAssetSearchOptions,
    search_graph_assets,
)
from backend.modules.search.benchmark import (
    BenchmarkReport,
    QueryJudgment,
    SearchBenchmarkHit,
    evaluate_search_run,
    load_judgments,
)

PROJECT_NAME = "Lodge Search Benchmark: Northstar Retail"
DEFAULT_INPUT_DIR = Path(".tmp/search-benchmark")
DEFAULT_OUTPUT_DIR = Path(".tmp/search-benchmark/ablations")


@dataclass(frozen=True)
class SearchConfig:
    name: str
    options: GraphAssetSearchOptions


def default_configs(top_k: int) -> tuple[SearchConfig, ...]:
    return (
        SearchConfig(
            "flat_lexical",
            GraphAssetSearchOptions(
                top_k=top_k,
                include_vector=False,
                include_opensearch=False,
                include_neighbors=False,
                include_graph_centrality=False,
                include_kind_intent=False,
            ),
        ),
        SearchConfig(
            "vector_only",
            GraphAssetSearchOptions(
                top_k=top_k,
                include_opensearch=False,
                include_name_match=False,
                include_neighbors=False,
                include_graph_centrality=False,
                include_kind_intent=False,
            ),
        ),
        SearchConfig(
            "hybrid_no_graph",
            GraphAssetSearchOptions(
                top_k=top_k,
                include_neighbors=False,
                include_graph_centrality=False,
                include_kind_intent=False,
            ),
        ),
        SearchConfig(
            "full_hybrid_graph",
            GraphAssetSearchOptions(
                top_k=top_k,
                include_neighbors=True,
                include_graph_centrality=True,
                include_kind_intent=True,
            ),
        ),
    )


def run_configs(
    session: Session,
    *,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    judgments: tuple[QueryJudgment, ...],
    id_to_ref: dict[tuple[str, str], str],
    top_k: int,
    embedder: Any | None = None,
    vectors: Any | None = None,
) -> dict[str, Any]:
    runs: dict[str, dict[str, tuple[SearchBenchmarkHit, ...]]] = {}
    reports: dict[str, BenchmarkReport] = {}
    top_hits: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for config in default_configs(top_k):
        config_runs: dict[str, tuple[SearchBenchmarkHit, ...]] = {}
        config_top_hits: dict[str, list[dict[str, Any]]] = {}
        for judgment in judgments:
            outcome = search_graph_assets(
                session,
                project_id=project_id,
                query=judgment.query,
                user_id=user_id,
                is_admin=True,
                options=config.options,
                embedder=embedder,
                vectors=vectors,
            )
            raw_hits = outcome.hits
            config_runs[judgment.id] = _benchmark_hits(raw_hits, id_to_ref=id_to_ref)
            config_top_hits[judgment.id] = [
                _compact_hit(hit, id_to_ref=id_to_ref) for hit in raw_hits[:5]
            ]
        runs[config.name] = config_runs
        reports[config.name] = evaluate_search_run(judgments, config_runs, k_values=(1, 5, 10))
        top_hits[config.name] = config_top_hits

    flat = reports["flat_lexical"]
    lifts = {
        name: {
            "ndcg_at_10_lift_vs_flat": report.ndcg_at_k[10] - flat.ndcg_at_k[10],
            "mrr_lift_vs_flat": report.mean_reciprocal_rank - flat.mean_reciprocal_rank,
            "locator_recall_at_1_lift_vs_flat": (
                (report.locator_recall_at_k[1] or 0.0) - (flat.locator_recall_at_k[1] or 0.0)
            ),
            "precision_at_5_lift_vs_flat": report.precision_at_k[5] - flat.precision_at_k[5],
        }
        for name, report in reports.items()
    }
    return {
        "runs": {
            name: {qid: [asdict(hit) for hit in hits] for qid, hits in run.items()}
            for name, run in runs.items()
        },
        "reports": {name: asdict(report) for name, report in reports.items()},
        "lifts": lifts,
        "top_hits": top_hits,
    }


def _benchmark_hits(
    hits: tuple[GraphAssetSearchHit, ...],
    *,
    id_to_ref: dict[tuple[str, str], str],
) -> tuple[SearchBenchmarkHit, ...]:
    return tuple(
        SearchBenchmarkHit(
            kind=hit.kind,
            asset_ref=id_to_ref.get((hit.kind, str(hit.asset_id)), f"{hit.kind}/{hit.asset_id}"),
            locator=dict(hit.locator) if hit.locator is not None else None,
            score=hit.score,
            signals=hit.signals,
            introduced_by=hit.introduced_by,
            source_ref_resolved=True,
        )
        for hit in hits
    )


def _compact_hit(
    hit: GraphAssetSearchHit,
    *,
    id_to_ref: dict[tuple[str, str], str],
) -> dict[str, Any]:
    return {
        "asset_ref": id_to_ref.get((hit.kind, str(hit.asset_id)), f"{hit.kind}/{hit.asset_id}"),
        "kind": hit.kind,
        "name": hit.name,
        "locator": dict(hit.locator) if hit.locator is not None else None,
        "score": round(hit.score, 4),
        "signals": list(hit.signals),
        "introduced_by": hit.introduced_by,
    }


def add_noise_documents(
    session: Session,
    *,
    project: Project,
    count_per_query: int,
) -> int:
    if count_per_query <= 0:
        return 0
    specs = (
        (
            "Weekly Sales Outlet Store Memo",
            "Weekly sales outlet stores new stores net_sales policy comparable sales.",
        ),
        (
            "Retention Risk Score Scratchpad",
            "Retention risk score transform produces customer high risk score notes.",
        ),
        (
            "Outlet Retention Network Brainstorm",
            "Graph view connecting outlet stores to retention risk network mapping.",
        ),
        (
            "Customer C-004 High Risk Clip",
            "Customer C-004 high risk evidence refund complaint return outlet order.",
        ),
        (
            "Sales Return Outlet Dashboard Draft",
            "Workspace summarizes sales returns outlet mix dashboard spreadsheet pivot.",
        ),
        (
            "Frozen Weekly Sales Citation Draft",
            "Frozen artifact cited for weekly sales definition publication report.",
        ),
    )
    created = 0
    for spec_index, (title, content) in enumerate(specs):
        for copy_index in range(count_per_query):
            suffix = f"{spec_index + 1}-{copy_index + 1}"
            doc = Document(
                title=f"{title} Noise {suffix}",
                source_path=f"benchmark/noise/{suffix}.md",
                mime_type="text/markdown",
                project_id=project.id,
                tenant_id=project.tenant_id,
                chunk_count=1,
                processing_status="complete",
                kind="text",
            )
            session.add(doc)
            session.flush()
            session.add(
                DocumentChunk(
                    document_id=doc.id,
                    chunk_index=0,
                    content=f"{content} This is a lexical distractor, not canonical evidence.",
                    token_count=20,
                    tenant_id=project.tenant_id,
                    metadata_json={"chunk_ref": f"noise-{suffix}"},
                )
            )
            created += 1
    session.flush()
    return created


def _build_retrieval_providers(session: Session) -> tuple[Any | None, Any | None]:
    """Embedder + vector store for the vector configs; (None, None) when
    no embedding model is configured (vector configs then return nothing,
    which the report makes visible rather than hiding)."""
    from backend.core.embeddings.factory import build_embedding_provider
    from backend.core.llm.dispatch import get_active_embedder
    from backend.core.settings.store import load_overrides
    from backend.core.vectors.pgvector import PgVectorStore

    try:
        load_overrides(session)
        cfg = get_active_embedder(session)
        embedder = build_embedding_provider(cfg)
        vectors = PgVectorStore(connection_string=settings.pgvector_connection_string)
        return embedder, vectors
    except Exception as exc:  # noqa: BLE001 - benchmark degrades, not fails
        print(f"warning: no embedder available ({exc}); vector configs will be empty")
        return None, None


def _load_id_to_ref(manifest_path: Path) -> dict[tuple[str, str], str]:
    raw = json.loads(manifest_path.read_text())
    assets = raw.get("assets")
    if not isinstance(assets, dict):
        raise ValueError("manifest must contain an assets object")
    out: dict[tuple[str, str], str] = {}
    for asset_ref, item in assets.items():
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "")
        asset_id = str(item.get("id") or "")
        if kind and asset_id:
            out[(kind, asset_id)] = str(asset_ref)
    return out


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-name", default=PROJECT_NAME)
    parser.add_argument("--user-email", default="admin@lodge.local")
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--noise-documents-per-query", type=int, default=0)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_INPUT_DIR / "manifest.json")
    parser.add_argument(
        "--judgments",
        type=Path,
        default=DEFAULT_INPUT_DIR / "resolved_judgments.json",
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    sync_url = settings.database_url.replace("+asyncpg", "")
    engine = create_engine(sync_url, echo=settings.database_echo)
    judgments = load_judgments(args.judgments)
    id_to_ref = _load_id_to_ref(args.manifest)

    with Session(engine) as session:
        project = session.exec(select(Project).where(Project.name == args.project_name)).first()
        if project is None:
            raise RuntimeError(f"project not found: {args.project_name}")
        user = session.exec(select(User).where(User.email == args.user_email)).first()
        if user is None:
            raise RuntimeError(f"user not found: {args.user_email}")
        noise_count = add_noise_documents(
            session,
            project=project,
            count_per_query=args.noise_documents_per_query,
        )
        project_payload = {"id": str(project.id), "name": project.name}
        embedder, vectors = _build_retrieval_providers(session)
        result = run_configs(
            session,
            project_id=project.id,
            user_id=user.id,
            judgments=judgments,
            id_to_ref=id_to_ref,
            top_k=args.top_k,
            embedder=embedder,
            vectors=vectors,
        )
        if noise_count:
            session.rollback()

    mode = "stress" if args.noise_documents_per_query else "canonical"
    output_path = args.output_dir / f"{mode}.json"
    payload = {
        "project": project_payload,
        "top_k": args.top_k,
        "noise_documents_per_query": args.noise_documents_per_query,
        "temporary_noise_documents": noise_count,
        **result,
    }
    output_path.write_text(json.dumps(payload, indent=2, sort_keys=True))
    print(f"Wrote ablation results: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
