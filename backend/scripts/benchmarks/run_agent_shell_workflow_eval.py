"""Run a real Codex workflow prompt through the shell/SDK agent surface.

This is intentionally a local-only evaluation. It creates a fresh project,
runs the production AgentLoop with the production tool registry, and writes the
complete event stream and usage totals to an artifact for review.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from sqlmodel import Session, create_engine, select

from backend.config import settings
from backend.core.agent.context import build_agent_context
from backend.core.agent.loop import AgentLoop
from backend.core.agent.project_context import load_project_context
from backend.core.agent.prompts import build_system_prompt
from backend.core.agent.tool_discovery import initially_visible_tools
from backend.core.auth.base import AuthUser
from backend.core.db.session import set_control_session_factory, set_session_factory
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation, Message
from backend.models.projects.projects import Project

ROWING_PROMPT = (
    "i need a full ontology over women's rowing. so basically for all d1 women's "
    "rowing, for all weights, need to get all the rosters and all their info, make "
    "an ontology over the teams and players all the way back to the earliest year "
    "that uw madison has rosters for. so for each school you need to find where "
    "their rosters are, we need to basically sync to those and loop over all their "
    "years to feed the ontoloyg, build relationships with the teams theyre from, "
    "and yeah"
)


def _local_database_url() -> str:
    url = settings.database_url.replace("+asyncpg", "")
    hostname = urlparse(url).hostname
    if hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError(
            f"refusing to run live agent eval against non-local database: {hostname}"
        )
    return url


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _create_eval_scope(
    session_factory,
    *,
    project_name: str,
    prompt: str,
) -> tuple[Project, User, Conversation, uuid.UUID]:
    with session_factory() as session:
        user = session.exec(select(User).where(User.email == "admin@lodge.local")).first()
        if user is None:
            raise RuntimeError("local admin@lodge.local is missing; run make seed-local")
        suffix = uuid.uuid4().hex[:8]
        project = Project(
            name=f"{project_name} {suffix}",
            description="Fresh local project for the shell/SDK workflow evaluation.",
            owner_id=user.id,
            tenant_id=user.tenant_id,
        )
        session.add(project)
        session.flush()
        conversation = Conversation(
            project_id=project.id,
            user_id=user.id,
            tenant_id=user.tenant_id,
            title="Shell workflow evaluation",
        )
        session.add(conversation)
        session.flush()
        session.add(
            Message(
                conversation_id=conversation.id,
                role="user",
                content=prompt,
                tenant_id=user.tenant_id,
            )
        )
        assistant = Message(
            conversation_id=conversation.id,
            role="assistant",
            content="Live shell/SDK evaluation is running.",
            metadata_json={"research_events": [], "turn_in_progress": True},
            tenant_id=user.tenant_id,
        )
        session.add(assistant)
        session.commit()
        session.refresh(project)
        session.refresh(conversation)
        session.refresh(assistant)
        return project, user, conversation, assistant.id


def _assistant_content(events: list[dict[str, Any]], *, finished: bool) -> str:
    text = "".join(
        str(row.get("text") or "") for row in events if row.get("type") in {"text", "text_final"}
    ).strip()
    if text:
        return text
    errors = [str(row.get("message") or "") for row in events if row.get("type") == "error"]
    if errors:
        return errors[-1]
    return (
        "Shell/SDK evaluation finished; inspect the complete activity transcript below."
        if finished
        else "Live shell/SDK evaluation is running."
    )


def _persist_assistant_transcript(
    session_factory,
    *,
    message_id: uuid.UUID,
    events: list[dict[str, Any]],
    finished: bool,
) -> None:
    with session_factory() as session:
        message = session.get(Message, message_id)
        if message is None:
            raise RuntimeError(f"evaluation assistant message disappeared: {message_id}")
        message.content = _assistant_content(events, finished=finished)
        message.metadata_json = {
            "research_events": events,
            **({} if finished else {"turn_in_progress": True}),
        }
        session.add(message)
        session.commit()


async def run_eval(args: argparse.Namespace) -> dict[str, Any]:
    engine = create_engine(_local_database_url(), echo=False)

    def session_factory() -> Session:
        return Session(engine, expire_on_commit=False)

    set_session_factory(session_factory)
    # A single-threaded tool: its control work can share the one engine.
    set_control_session_factory(session_factory)
    project, user, conversation, assistant_message_id = _create_eval_scope(
        session_factory,
        project_name=args.project_name,
        prompt=args.prompt,
    )
    auth_user = AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
        tenant_id=user.tenant_id,
    )
    tools, data_sources = build_agent_context(
        project_id=project.id,
        user_id=user.id,
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        conversation_id=conversation.id,
        auth_user=auth_user,
        request_text=args.prompt,
    )
    visible = initially_visible_tools(tools)
    agent = AgentLoop(
        api_key="",
        model=args.model,
        provider="chatgpt_codex",
        client_type="chatgpt_codex",
        supports_reasoning=True,
        max_tokens=args.max_output_tokens,
        context_window=args.context_window,
        max_iterations=args.max_iterations,
        permission_mode="auto",
        tools=tools,
        system_prompt=build_system_prompt(
            project.name,
            visible,
            data_sources,
            project_context=await load_project_context(tools),
        ),
        conversation_id=conversation.id,
        user_id=user.id,
    )

    args.events.parent.mkdir(parents=True, exist_ok=True)
    events: list[dict[str, Any]] = []
    started = time.monotonic()
    last_transcript_checkpoint = started
    with args.events.open("w", encoding="utf-8") as event_file:
        try:
            async for event in agent.run([{"role": "user", "content": args.prompt}]):
                row = _jsonable({"type": event.type, **event.data})
                events.append(row)
                event_file.write(json.dumps(row, sort_keys=True) + "\n")
                event_file.flush()
                now = time.monotonic()
                if now - last_transcript_checkpoint >= 10:
                    _persist_assistant_transcript(
                        session_factory,
                        message_id=assistant_message_id,
                        events=events,
                        finished=False,
                    )
                    last_transcript_checkpoint = now
        except BaseException:
            _persist_assistant_transcript(
                session_factory,
                message_id=assistant_message_id,
                events=events,
                finished=True,
            )
            raise
    _persist_assistant_transcript(
        session_factory,
        message_id=assistant_message_id,
        events=events,
        finished=True,
    )

    tool_starts = [row for row in events if row.get("type") == "tool_start"]
    tool_results = [row for row in events if row.get("type") == "tool_result"]
    return {
        "prompt": args.prompt,
        "model": args.model,
        "project_id": str(project.id),
        "conversation_id": str(conversation.id),
        "elapsed_seconds": time.monotonic() - started,
        "visible_model_tools": [tool.name() for tool in visible],
        "dispatchable_capability_count": len(tools),
        "event_count": len(events),
        "tool_start_count": len(tool_starts),
        "tool_result_count": len(tool_results),
        "tool_calls_by_name": {
            name: sum(row.get("tool") == name for row in tool_starts)
            for name in sorted({str(row.get("tool")) for row in tool_starts})
        },
        "usage": {
            "input_tokens": agent.total_input_tokens,
            "cached_input_tokens": agent.total_cached_input_tokens,
            "output_tokens": agent.total_output_tokens,
        },
        "events_path": str(args.events),
        "events": events,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-live-model", action="store_true")
    parser.add_argument("--prompt", default=ROWING_PROMPT)
    parser.add_argument("--project-name", default="Women's Rowing Shell Eval")
    parser.add_argument("--model", default="gpt-5.6-sol")
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=None,
        help=(
            "Optional emergency ceiling for a targeted test. Omit it to use the "
            "production runaway backstop; it is not a normal work budget."
        ),
    )
    parser.add_argument("--max-output-tokens", type=int, default=32_000)
    parser.add_argument("--context-window", type=int, default=400_000)
    parser.add_argument("--output", type=Path, default=Path(".tmp/shell-rowing-eval-v2.json"))
    parser.add_argument(
        "--events",
        type=Path,
        default=Path(".tmp/shell-rowing-eval-v2.events.jsonl"),
    )
    args = parser.parse_args()
    if not args.confirm_live_model:
        parser.error("--confirm-live-model is required because this invokes a real Codex model")
    if args.max_iterations is not None and args.max_iterations < 1:
        parser.error("--max-iterations must be positive")
    return args


def main() -> int:
    args = parse_args()
    report = asyncio.run(run_eval(args))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "events"}, indent=2))
    print(f"Wrote complete eval artifact: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
