"""Tell a reader's missing source access apart from every other model refusal.

``lodge_model_snapshot_command`` raised the same error for a forged proof, an
unavailable reader, saved content that changed after capture, and a reader who
may not open the original inputs. A history list can leave out only the last
kind, so those refusals now name a constraint. Their SQLSTATE stays ``42501``:
code that does not read the name refuses exactly as before.

The command checks the proof, the reader and the saved digests before it looks
at source access. The model itself is one of those sources, so a refused check
is repeated with the model alone: a reader who cannot open the model, or whose
access ended meanwhile, is refused without the name.

Revision ID: 0944_model_source_refusal
Revises: 0943_table_rows_open
"""

from alembic import op
from sqlalchemy import text

from backend.migrations.lock_retry import execute_with_lock_retries
from backend.migrations.tenant_access_patches import Edit, apply

revision = "0944_model_source_refusal"
down_revision = "0943_table_rows_open"
branch_labels = None
depends_on = None

_SIGNATURE = "public.lodge_model_snapshot_command(text,text,text)"
_NAMED = "USING ERRCODE='42501',CONSTRAINT='model_source_access'"

_DIGESTS_CHECKED = (
    "        RAISE EXCEPTION 'Original model input evidence changed'"
    " USING ERRCODE='42501'; END IF;\n"
)
_EVIDENCE = (
    "    evidence:=lodge_private.model_source_evidence(project,tenant,actor,captured.sources);\n"
)
_SOURCES = _DIGESTS_CHECKED + _EVIDENCE
_SOURCES_NAMED = (
    _DIGESTS_CHECKED
    + "    BEGIN\n    "
    + _EVIDENCE
    + "    EXCEPTION WHEN insufficient_privilege THEN\n"
    "        PERFORM lodge_private.model_source_evidence(project,tenant,actor,jsonb_build_array(\n"
    "            jsonb_build_object('asset_kind','model',\n"
    "                'asset_id',coalesce(run.model_id,version.model_id))));\n"
    f"        RAISE EXCEPTION 'A model source is unavailable to this reader' {_NAMED};\n"
    "    END;\n"
)
_WITHDRAWN = "'Model source access was withdrawn' USING ERRCODE='42501'"
_WITHDRAWN_NAMED = f"'Model source access was withdrawn' {_NAMED}"
_EDITS = ((_SOURCES, _SOURCES_NAMED), (_WITHDRAWN, _WITHDRAWN_NAMED))


def _replace_command(edits: tuple[tuple[str, str], ...]) -> None:
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
        {"signature": _SIGNATURE},
    )
    if all(new in definition for _old, new in edits):
        # An interrupted deploy committed this function before its revision.
        return
    patched = apply(_SIGNATURE, definition, tuple(Edit(old, new) for old, new in edits))
    execute_with_lock_retries(
        op,
        ["SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='5s';\n" + patched],
        attempts=40,
    )


def upgrade() -> None:
    _replace_command(_EDITS)


def downgrade() -> None:
    _replace_command(tuple((new, old) for old, new in _EDITS))
