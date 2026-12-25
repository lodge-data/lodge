#!/usr/bin/env python3
"""Scan real agent conversations for platform guide signals (read-only).

Reads every finished assistant message in the window (only its tool calls
and failed tool results leave the database), runs each rule's
production detector over its tool calls, and groups failed tool calls by tool,
error kind and a redacted error template. The JSON report carries no prompts,
answers, tool inputs or raw errors (templates are redacted best effort, so
the file is created owner-only); it names internal message ids so an
operator with access can open the transcripts behind a signal.

The database URL must be given explicitly in PLATFORM_GUIDE_SIGNALS_DATABASE_URL
and should be a read-only role that can see every tenant. The session is
read-only; nothing is written.

    PLATFORM_GUIDE_SIGNALS_DATABASE_URL=... ./scripts/dev-local-env.sh -- uv run \\
        python scripts/platform-guide-signals.py --since 2026-11-01 --out signals.json

Drafting from a report: turn a recurring violation or error template into a
new rule (with sources and an eval case) or a sharper existing rule, in a PR.
Never paste message content into the repository.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import Connection, create_engine, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.core.agent.platform_guide.model import load_guide  # noqa: E402
from backend.core.agent.platform_guide.signals import Trace, summarize  # noqa: E402

PAGE_SIZE = 500
_PAGE = text(
    """
    SELECT m.id::text AS message_id, c.project_id::text AS project_id, m.created_at,
           jsonb_path_query_array(
               (m.metadata -> 'research_events')::jsonb,
               '$[*] ? (@.type == "tool_start" || (@.type == "tool_result" && @.is_error == true))'
           ) AS events
    FROM messages m
    JOIN conversations c ON c.id = m.conversation_id
    WHERE m.role = 'assistant'
      AND m.created_at >= :since AND m.created_at < :until
      AND NOT COALESCE((m.metadata ->> 'turn_in_progress')::boolean, false)
      AND (m.created_at, m.id) > (:after_at, CAST(:after_id AS uuid))
    ORDER BY m.created_at, m.id
    LIMIT :limit
    """
)


def page_traces(
    connection: Connection, since: datetime, until: datetime, page_size: int = PAGE_SIZE
) -> Iterator[Trace]:
    """Every finished assistant message in the window, keyset-paged by (created_at, id)."""

    after_at, after_id = since, "00000000-0000-0000-0000-000000000000"
    while True:
        params = {
            "since": since,
            "until": until,
            "after_at": after_at,
            "after_id": after_id,
            "limit": page_size,
        }
        rows = connection.execute(_PAGE, params).mappings().all()
        for row in rows:
            events = row["events"] if isinstance(row["events"], list) else []
            yield Trace(row["message_id"], row["project_id"], events)
        if len(rows) < page_size:
            return
        after_at, after_id = rows[-1]["created_at"], rows[-1]["message_id"]


def traces(url: str, since: datetime, until: datetime) -> Iterator[Trace]:
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            yield from page_traces(connection, since, until)
    finally:
        engine.dispose()


def _date(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--since", required=True, type=_date, help="ISO date or datetime (UTC)")
    parser.add_argument("--until", type=_date, default=datetime.now(timezone.utc))
    parser.add_argument("--out", required=True, help="report path (keep it out of the repo)")
    args = parser.parse_args()
    url = os.environ.get("PLATFORM_GUIDE_SIGNALS_DATABASE_URL")
    if not url:
        raise SystemExit("Set PLATFORM_GUIDE_SIGNALS_DATABASE_URL to a read-only database URL")
    out = Path(args.out).resolve()
    if out.is_relative_to(ROOT):
        raise SystemExit("Write the report outside the repository; it names production ids")
    report: dict[str, Any] = {
        "since": args.since.isoformat(),
        "until": args.until.isoformat(),
        **summarize(load_guide(), traces(url, args.since, args.until)),
    }
    # Owner-only from creation: error templates can still hold unquoted tenant values.
    descriptor = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(report, indent=2))
    out.chmod(0o600)
    print(
        f"Scanned {report['scanned_messages']} messages in {report['projects']} projects: "
        f"{sum(v['count'] for v in report['rule_violations'])} rule violations, "
        f"{sum(e['count'] for e in report['tool_errors'])} failed tool calls. Report: {out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
