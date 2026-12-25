"""Fold repeated blocked ontology-contract runs into one run per standing block.

One transaction per source, so an interrupted run loses nothing and rerunning
it skips sources already folded. See
`backend.modules.ontology.asset_contracts.blocked_compaction`.

Usage:
    uv run python -m backend.scripts.repairs.compact_blocked_contract_runs
"""

from __future__ import annotations

import time

from sqlmodel import Session

from backend.modules.ontology.asset_contracts.blocked_compaction import (
    blocked_sources,
    compact_source,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine


def main() -> None:
    engine = create_ontology_cli_engine()
    started = time.monotonic()
    deleted = folded = 0
    with Session(engine) as session:
        sources = blocked_sources(session)
        session.commit()  # end the listing's read transaction before the per-source ones
        for index, source in enumerate(sources, start=1):
            result = compact_source(session, source)
            session.commit()
            deleted += result.runs_deleted
            folded += result.streaks_folded
            print(
                f"{index}/{len(sources)} {source.source_asset_kind}:{source.source_asset_id} "
                f"folded={result.streaks_folded} deleted={result.runs_deleted} "
                f"elapsed={time.monotonic() - started:.0f}s",
                flush=True,
            )
    print(f"done: sources={len(sources)} streaks={folded} deleted={deleted}", flush=True)


if __name__ == "__main__":
    main()
