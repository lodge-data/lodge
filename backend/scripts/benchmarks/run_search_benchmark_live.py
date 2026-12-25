"""Run the search benchmark through the real Lodge agent loop.

The runner uses a deterministic OpenAI-compatible client shim so the
LLM layer reliably calls the target tool once per benchmark query. The
tool execution, source-ref enforcement, event stream, registry wiring,
and benchmark scoring all run through production code paths.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from sqlmodel import Session, create_engine, select

from backend.config import settings
from backend.core.agent.context import build_agent_context
from backend.core.agent.loop import AgentLoop
from backend.core.agent.prompts import build_system_prompt
from backend.core.auth.base import AuthUser
from backend.core.db.session import set_control_session_factory, set_session_factory
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.search.benchmark import (
    SearchBenchmarkHit,
    evaluate_search_run,
    load_judgments,
)

PROJECT_NAME = "Lodge Search Benchmark: Northstar Retail"
DEFAULT_INPUT_DIR = Path(".tmp/search-benchmark")
DEFAULT_OUTPUT_DIR = Path(".tmp/search-benchmark/live-agent")
DEFAULT_TOOL_NAME = "search_project_assets"


class _AsyncStream:
    def __init__(self, chunks: list[Any]):
        self._chunks = chunks

    def __aiter__(self) -> "_AsyncStream":
        self._index = 0
        return self

    async def __anext__(self) -> Any:
        if self._index >= len(self._chunks):
            raise StopAsyncIteration
        chunk = self._chunks[self._index]
        self._index += 1
        return chunk


class _DeterministicCompletions:
    def __init__(self, *, tool_name: str, query: str, top_k: int):
        self._tool_name = tool_name
        self._query = query
        self._top_k = top_k

    async def create(self, **kwargs: Any) -> _AsyncStream:
        messages = kwargs.get("messages") or []
        if any(message.get("role") == "tool" for message in messages):
            return _AsyncStream([_text_chunk("Done.")])
        args = json.dumps(
            {
                "query": self._query,
                "top_k": self._top_k,
                "include_neighbors": True,
            }
        )
        return _AsyncStream([_tool_call_chunk(self._tool_name, args)])


class _DeterministicClient:
    def __init__(self, *, tool_name: str, query: str, top_k: int):
        self.chat = SimpleNamespace(
            completions=_DeterministicCompletions(
                tool_name=tool_name,
                query=query,
                top_k=top_k,
            )
        )


def _tool_call_chunk(tool_name: str, args: str) -> Any:
    tool_call = SimpleNamespace(
        index=0,
        id=f"call_{uuid.uuid4().hex[:12]}",
        function=SimpleNamespace(name=tool_name, arguments=args),
        extra_content=None,
        model_extra={},
    )
    delta = SimpleNamespace(content=None, tool_calls=[tool_call])
    return SimpleNamespace(usage=None, choices=[SimpleNamespace(delta=delta)])


def _text_chunk(text: str) -> Any:
    delta = SimpleNamespace(content=text, tool_calls=None)
    return SimpleNamespace(usage=None, choices=[SimpleNamespace(delta=delta)])


async def run_one_query(
    *,
    project: Project,
    user: User,
    session_factory,
    query: str,
    tool_name: str,
    top_k: int,
    embedder: Any | None = None,
    vectors: Any | None = None,
) -> dict[str, Any]:
    auth_user = AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
    )
    tools, data_sources = build_agent_context(
        project_id=project.id,
        user_id=user.id,
        embedder=embedder,
        vectors=vectors,
        session_factory=session_factory,
        auth_user=auth_user,
    )
    if tool_name not in {tool.name() for tool in tools}:
        raise RuntimeError(f"agent registry did not expose tool {tool_name!r}")

    from backend.core.agent.tool_discovery import initially_visible_tools

    agent = AgentLoop(
        api_key="benchmark",
        model="deterministic-tool-caller",
        # Headless benchmark: nobody to prompt.
        permission_mode="auto",
        tools=tools,
        system_prompt=build_system_prompt(
            project.name,
            initially_visible_tools(tools),
            data_sources,
        ),
    )
    # Deterministic test shim stands in for the provider client.
    agent._client = _DeterministicClient(  # type: ignore[assignment]
        tool_name=tool_name, query=query, top_k=top_k
    )

    events: list[dict[str, Any]] = []
    async for event in agent.run([{"role": "user", "content": query}]):
        events.append({"type": event.type, **event.data})
    return {
        "query": query,
        "events": events,
        "tool_result": _extract_tool_result(events, tool_name),
        "available_tools": sorted(tool.name() for tool in tools),
    }


def _extract_tool_result(events: list[dict[str, Any]], tool_name: str) -> dict[str, Any]:
    for event in events:
        if event.get("type") != "tool_result" or event.get("tool") != tool_name:
            continue
        result = event.get("result")
        if isinstance(result, dict):
            return result
    raise RuntimeError(f"agent did not return a result for {tool_name}")


def _benchmark_hits(
    tool_result: dict[str, Any],
    *,
    id_to_ref: dict[tuple[str, str], str],
) -> tuple[SearchBenchmarkHit, ...]:
    hits: list[SearchBenchmarkHit] = []
    for raw_hit in tool_result.get("results", []):
        if not isinstance(raw_hit, dict):
            continue
        kind = str(raw_hit.get("kind") or "")
        asset_id = str(raw_hit.get("asset_id") or "")
        if not kind or not asset_id:
            continue
        source_refs = raw_hit.get("source_refs")
        source_ref_resolved = (
            isinstance(source_refs, list)
            and any(
                isinstance(ref, dict)
                and ref.get("kind") == kind
                and str(ref.get("id")) == asset_id
                for ref in source_refs
            )
        )
        hits.append(
            SearchBenchmarkHit(
                kind=kind,
                asset_ref=id_to_ref.get((kind, asset_id), f"{kind}/{asset_id}"),
                locator=(
                    raw_hit.get("locator") if isinstance(raw_hit.get("locator"), dict) else None
                ),
                score=float(raw_hit.get("score") or 0.0),
                signals=tuple(str(signal) for signal in raw_hit.get("signals", []) or ()),
                introduced_by=(
                    str(raw_hit["introduced_by"])
                    if raw_hit.get("introduced_by") is not None
                    else None
                ),
                source_ref_resolved=source_ref_resolved,
            )
        )
    return tuple(hits)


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


async def run_benchmark(args: argparse.Namespace) -> dict[str, Any]:
    sync_url = settings.database_url.replace("+asyncpg", "")
    engine = create_engine(sync_url, echo=settings.database_echo)

    def session_factory() -> Session:
        return Session(engine)

    set_session_factory(session_factory)
    # A single-threaded tool: its control work can share the one engine.
    set_control_session_factory(session_factory)
    with session_factory() as session:
        project = (
            session.get(Project, uuid.UUID(args.project_id))
            if args.project_id
            else session.exec(select(Project).where(Project.name == args.project_name)).first()
        )
        if project is None:
            raise RuntimeError(f"project not found: {args.project_id or args.project_name}")
        user = session.exec(select(User).where(User.email == args.user_email)).first()
        if user is None:
            raise RuntimeError(f"user not found: {args.user_email}")
        project_id = project.id
        project_name = project.name
        user_id = user.id

    judgments = load_judgments(args.judgments)
    id_to_ref = _load_id_to_ref(args.manifest)
    with session_factory() as session:
        embedder, vectors = _build_retrieval_providers(session)
    runs: dict[str, tuple[SearchBenchmarkHit, ...]] = {}
    event_log: list[dict[str, Any]] = []
    for judgment in judgments:
        with session_factory() as session:
            project = session.get(Project, project_id)
            user = session.get(User, user_id)
            if project is None or user is None:
                raise RuntimeError("project or user disappeared during benchmark run")
            result = await run_one_query(
                project=project,
                user=user,
                session_factory=session_factory,
                query=judgment.query,
                tool_name=args.tool_name,
                top_k=args.top_k,
                embedder=embedder,
                vectors=vectors,
            )
        runs[judgment.id] = _benchmark_hits(result["tool_result"], id_to_ref=id_to_ref)
        event_log.append({"query_id": judgment.id, **result})

    report = evaluate_search_run(judgments, runs, k_values=(1, 5, 10))
    return {
        "project": {"id": str(project_id), "name": project_name},
        "tool": args.tool_name,
        "top_k": args.top_k,
        "run": {
            qid: [asdict(hit) for hit in hits]
            for qid, hits in runs.items()
        },
        "events": event_log,
        "report": asdict(report),
    }


def _build_retrieval_providers(session: Session) -> tuple[Any | None, Any | None]:
    from backend.core.embeddings.factory import build_embedding_provider
    from backend.core.llm.dispatch import get_active_embedder
    from backend.core.settings.store import load_overrides
    from backend.core.vectors.pgvector import PgVectorStore

    try:
        load_overrides(session)
        cfg = get_active_embedder(session)
        return (
            build_embedding_provider(cfg),
            PgVectorStore(connection_string=settings.pgvector_connection_string),
        )
    except Exception as exc:  # noqa: BLE001 - degrade to lexical-only
        print(f"warning: no embedder available ({exc}); running without vector source")
        return None, None


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", default="")
    parser.add_argument("--project-name", default=PROJECT_NAME)
    parser.add_argument("--user-email", default="admin@lodge.local")
    parser.add_argument("--tool-name", default=DEFAULT_TOOL_NAME)
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_INPUT_DIR / "manifest.json",
    )
    parser.add_argument(
        "--judgments",
        type=Path,
        default=DEFAULT_INPUT_DIR / "resolved_judgments.json",
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    return parser.parse_args(argv)


async def async_main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    result = await run_benchmark(args)
    (args.output_dir / "run.json").write_text(json.dumps(result["run"], indent=2, sort_keys=True))
    (args.output_dir / "events.json").write_text(
        json.dumps(result["events"], indent=2, sort_keys=True)
    )
    (args.output_dir / "report.json").write_text(
        json.dumps(result["report"], indent=2, sort_keys=True)
    )
    (args.output_dir / "summary.json").write_text(
        json.dumps(
            {
                "project": result["project"],
                "tool": result["tool"],
                "top_k": result["top_k"],
                "metrics": result["report"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    print(f"Ran live agent benchmark for {result['project']['name']} ({result['project']['id']})")
    print(f"Wrote run: {args.output_dir / 'run.json'}")
    print(f"Wrote report: {args.output_dir / 'report.json'}")
    return 0


def main() -> int:
    return asyncio.run(async_main())


if __name__ == "__main__":
    raise SystemExit(main())
