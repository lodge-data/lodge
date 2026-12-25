"""Legacy access policies that revisions 0705 and 0706 used to convert.

The conversion ran each stored policy through the live access code. That code
has needed revision 0828 since 4 November 2026, so it can no longer run on a
database this old. A database that still holds such policies is refused, with
nothing changed for them, instead of being upgraded without its restrictions.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

LAST_CONVERTING_BUILD = "Lodge source from before 4 November 2026"


class LegacyPoliciesPresent(RuntimeError):
    """The database holds access policies this release cannot convert."""


def refuse_legacy_policies(revision: str, what: str, projects: Sequence[Any]) -> None:
    if projects:
        raise LegacyPoliciesPresent(
            f"{len(projects)} project(s) still use {what}, which this release cannot convert. "
            f"Back up the database, upgrade it to revision {revision} with "
            f"{LAST_CONVERTING_BUILD}, then run this upgrade again. "
            f"Projects: {', '.join(str(project) for project in projects[:10])}"
        )


def snapshot_rows(
    session: Session, revision: str, table: str, where: str, params: dict[str, Any]
) -> None:
    """Retain complete original rows; the legacy table is the only source of truth."""
    project = "NULL::uuid" if table == "principal_subject_bindings" else "s.project_id"
    session.execute(
        text(
            "INSERT INTO lodge_private.legacy_access_sources(source_table,source_id,revision,"
            "tenant_id,project_id,source_snapshot,snapshot_digest) "
            f"SELECT '{table}',s.id,:revision,s.tenant_id,{project},to_jsonb(s),"
            "encode(public.digest(to_jsonb(s)::text,'sha256'),'hex') "
            f"FROM public.{table} s WHERE {where} ON CONFLICT DO NOTHING"
        ),
        {**params, "revision": revision},
    )


__all__ = ["LegacyPoliciesPresent", "refuse_legacy_policies", "snapshot_rows"]
