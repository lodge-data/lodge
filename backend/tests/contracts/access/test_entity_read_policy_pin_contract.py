"""The entity read policies are exactly the ones lodge_link_endpoints_known re-implements.

``lodge_link_endpoints_known`` (migration 0840) is a definer that decides whether the
caller can see an entity from a primary-key lookup, so cross-project links read fast.
It re-implements every SELECT policy on ``entities``. A change to those policies that
it does not mirror would let a link show an entity its reader cannot see.
"""

from __future__ import annotations

import hashlib

from sqlalchemy import text
from sqlalchemy.engine import Engine

PINNED_NAMES = (
    "lodge_access_record_hold",
    "lodge_project_read",
    "lodge_record_access",
    "lodge_tenant_read_open",
)
PINNED_SHA256 = "bd285e5b458d3e712b47ad620ad5e957da1b38569c01cb27bbc12e9ccccab6aa"

_READ_POLICIES = text(
    "SELECT polname, polcmd::text, polpermissive, "
    "coalesce(pg_get_expr(polqual, polrelid), '') FROM pg_catalog.pg_policy "
    "WHERE polrelid = 'public.entities'::regclass AND polcmd IN ('r', '*') ORDER BY polname"
)


def test_entity_read_policies_match_the_link_endpoint_fast_path(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        rows = connection.execute(_READ_POLICIES).all()
    names = tuple(row[0] for row in rows)
    canonical = "\n".join(
        f"{name}|{command}|{permissive}|{' '.join(qual.split())}"
        for name, command, permissive, qual in rows
    )
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    assert (names, digest) == (PINNED_NAMES, PINNED_SHA256), (
        "The SELECT policies on entities changed. lodge_link_endpoints_known in "
        "backend/migrations/sql/0840_cross_project_functions.template.sql re-implements "
        "them (with lodge_entity_read_inputs), so update it in a new migration to decide "
        "exactly as the new policies do, then re-pin the names and hash here. "
        f"Found {names} with sha256 {digest}."
    )
