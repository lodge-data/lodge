"""Version the materialized inputs of current-only shared summaries."""

from sqlalchemy import text
from sqlmodel import Session

from backend.migrations.read_version_triggers import trigger_names
from backend.migrations.summary_input_versions import SUMMARY_INPUT_TABLES
from backend.modules.ontology.read_cache.fence import triggers_installed


def summary_input_triggers_installed(session: Session) -> bool:
    """Fail closed if any input or relationship version trigger is missing."""
    if not triggers_installed(session, relationships=True):
        return False
    rows = session.execute(
        text("""SELECT tgrelid::regclass::text, tgname FROM pg_trigger
                WHERE tgrelid::regclass::text = ANY(:tables)
                  AND tgname = ANY(:names) AND tgenabled IN ('O', 'A')"""),
        {"tables": [item.table for item in SUMMARY_INPUT_TABLES], "names": trigger_names()},
    ).all()
    return len(rows) == len(SUMMARY_INPUT_TABLES) * len(trigger_names())
