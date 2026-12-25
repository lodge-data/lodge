"""Give tenant rows the tenant their parent already has, before policing them.

Tenant row security (``backend.core.db.tenant_policies``) hides a row from a
tenant unless the row carries that tenant, or carries none and sits in one of
the tenant's projects. Some rows break that rule today:

* a pipeline run stamped with the tenant a project had before it moved, which
  its current tenant would stop seeing, and
* rows in tables without ``project_id`` written with no tenant although their
  parent or owner has one (a system administrator's messages in a tenant
  conversation, audit entries of a tenant's pipeline run, a tenant member's
  token usage or API keys), which no tenant would see, export or erase.

Each step copies the parent's tenant in bounded batches. Every changed row is
recorded in ``tenant_backfill_ledger`` with its previous tenant first, so the
backfill can be reversed exactly (``revert_tenant_backfill``). Steps run as the
schema owner, which row security does not apply to, and are safe to re-run: a
row that already matches is not selected again.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import text

LEDGER_TABLE = "tenant_backfill_ledger"
BATCH_SIZE = 5_000

CREATE_LEDGER_SQL = f"""
CREATE TABLE IF NOT EXISTS {LEDGER_TABLE} (
    id bigserial PRIMARY KEY,
    table_name text NOT NULL,
    row_key jsonb NOT NULL,
    previous_tenant_id uuid,
    tenant_id uuid NOT NULL,
    reason text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_{LEDGER_TABLE}_table_name ON {LEDGER_TABLE} (table_name)
"""


@dataclass(frozen=True)
class BackfillStep:
    """One table's rows that should carry their parent's tenant.

    ``source`` is a FROM clause naming the target table ``target`` and whatever
    it joins to, and ``derived`` is the tenant the row should carry. By default
    a step fills rows that have no tenant while ``derived`` has one;
    ``condition`` replaces that selection. ``key_columns`` names the row's
    primary key with each column's type, so ledgered keys are matched back
    through the key's index.
    """

    table: str
    reason: str
    source: str
    derived: str
    condition: str | None = None
    key_columns: tuple[tuple[str, str], ...] = (("id", "uuid"),)

    @property
    def selection(self) -> str:
        if self.condition is not None:
            return self.condition
        return f"target.tenant_id IS NULL AND {self.derived} IS NOT NULL"

    def key_object(self, alias: str) -> str:
        pairs = ", ".join(f"'{column}', {alias}.{column}" for column, _ in self.key_columns)
        return f"jsonb_build_object({pairs})"

    def matches_ledger(self, ledger: str) -> str:
        return " AND ".join(
            f"{self.table}.{column} = ({ledger}.row_key ->> '{column}')::{sql_type}"
            for column, sql_type in self.key_columns
        )


STEPS: tuple[BackfillStep, ...] = (
    BackfillStep(
        table="pipeline_runs",
        reason="run kept the tenant its project had before the project moved",
        source="pipeline_runs target JOIN projects p ON p.id = target.project_id",
        derived="p.tenant_id",
        condition=(
            "target.tenant_id IS NOT NULL AND p.tenant_id IS NOT NULL "
            "AND target.tenant_id <> p.tenant_id"
        ),
    ),
    BackfillStep(
        table="conversations",
        reason="conversation written without a tenant in a tenant's project",
        source="conversations target JOIN projects p ON p.id = target.project_id",
        derived="p.tenant_id",
    ),
    BackfillStep(
        table="messages",
        reason="message written without a tenant in a tenant's conversation",
        source=(
            "messages target JOIN conversations parent ON parent.id = target.conversation_id "
            "LEFT JOIN projects p ON p.id = parent.project_id"
        ),
        derived="COALESCE(parent.tenant_id, p.tenant_id)",
    ),
    BackfillStep(
        table="pipeline_audit",
        reason="audit entry written without a tenant for a tenant's pipeline run",
        source=(
            "pipeline_audit target JOIN pipeline_runs parent ON parent.id = target.run_id "
            "LEFT JOIN projects p ON p.id = parent.project_id"
        ),
        derived="COALESCE(p.tenant_id, parent.tenant_id)",
    ),
    BackfillStep(
        table="connector_stream_states",
        key_columns=(("connector_id", "uuid"), ("stream_name", "text")),
        reason="stream state written without a tenant for a tenant's connector",
        source=(
            "connector_stream_states target "
            "JOIN connector_configs parent ON parent.id = target.connector_id "
            "LEFT JOIN projects p ON p.id = parent.project_id"
        ),
        derived="COALESCE(parent.tenant_id, p.tenant_id)",
    ),
    BackfillStep(
        table="webhook_deliveries",
        reason="delivery written without a tenant for a tenant's subscription",
        source=(
            "webhook_deliveries target "
            "JOIN webhook_subscriptions parent ON parent.id = target.subscription_id "
            "LEFT JOIN projects p ON p.id = parent.project_id"
        ),
        derived="COALESCE(parent.tenant_id, p.tenant_id)",
    ),
    BackfillStep(
        table="token_usage",
        reason="usage written without a tenant for a tenant's conversation or member",
        source=(
            "token_usage target "
            "LEFT JOIN conversations parent ON parent.id = target.conversation_id "
            "LEFT JOIN projects p ON p.id = parent.project_id "
            "LEFT JOIN users u ON u.id = target.user_id"
        ),
        derived="COALESCE(parent.tenant_id, p.tenant_id, u.tenant_id)",
    ),
    BackfillStep(
        table="search_queries",
        reason="search written without a tenant by a tenant's member",
        source="search_queries target JOIN users u ON u.id = target.user_id",
        derived="u.tenant_id",
    ),
    BackfillStep(
        table="api_keys",
        reason="key written without a tenant for a tenant's member or service account",
        source=(
            "api_keys target "
            "LEFT JOIN users u ON u.id = target.user_id "
            "LEFT JOIN service_accounts sa ON sa.id = target.service_account_id"
        ),
        derived="COALESCE(u.tenant_id, sa.tenant_id)",
    ),
)


def _batch_sql(step: BackfillStep) -> str:
    selected = ", ".join(f"target.{column}" for column, _ in step.key_columns)
    match = " AND ".join(
        f"{step.table}.{column} = picked.{column}" for column, _ in step.key_columns
    )
    return f"""
        WITH picked AS (
            SELECT {selected}, target.tenant_id AS previous_tenant_id,
                   {step.derived} AS derived_tenant_id, {step.key_object("target")} AS row_key
            FROM {step.source}
            WHERE {step.selection}
            LIMIT :batch_size
            FOR UPDATE OF target
        ), logged AS (
            INSERT INTO {LEDGER_TABLE}
                (table_name, row_key, previous_tenant_id, tenant_id, reason)
            SELECT :table_name, row_key, previous_tenant_id, derived_tenant_id, :reason
            FROM picked
        )
        UPDATE {step.table} SET tenant_id = picked.derived_tenant_id
        FROM picked
        WHERE {match}
    """


def run_tenant_backfill(connection: Any, *, batch_size: int = BATCH_SIZE) -> dict[str, int]:
    """Run every step to completion on an autocommit owner connection.

    Each batch commits on its own, so a long table never holds one large
    transaction, and an interrupted run resumes where it stopped.
    """

    connection.execute(text(CREATE_LEDGER_SQL))
    changed: dict[str, int] = {}
    for step in STEPS:
        statement = text(_batch_sql(step))
        total = 0
        while True:
            result = connection.execute(
                statement,
                {"batch_size": batch_size, "table_name": step.table, "reason": step.reason},
            )
            count = max(result.rowcount or 0, 0)
            total += count
            # A batch waits for rows a live writer holds rather than skipping
            # them, so every qualifying row is reached; the run ends when no
            # row qualifies any more.
            if count == 0:
                break
        changed[step.table] = total
    return changed


def revert_tenant_backfill(connection: Any) -> dict[str, int]:
    """Restore every ledgered row's previous tenant, newest change first."""

    reverted: dict[str, int] = {}
    exists = connection.execute(
        text("SELECT to_regclass(:name) IS NOT NULL"), {"name": LEDGER_TABLE}
    ).scalar_one()
    if not exists:
        return reverted
    for step in reversed(STEPS):
        result = connection.execute(
            text(
                f"""
                UPDATE {step.table} SET tenant_id = ledger.previous_tenant_id
                FROM {LEDGER_TABLE} ledger
                WHERE ledger.table_name = :table_name AND {step.matches_ledger("ledger")}
                  AND {step.table}.tenant_id = ledger.tenant_id
                """
            ),
            {"table_name": step.table},
        )
        reverted[step.table] = max(result.rowcount or 0, 0)
    return reverted


__all__ = [
    "BATCH_SIZE",
    "CREATE_LEDGER_SQL",
    "LEDGER_TABLE",
    "STEPS",
    "BackfillStep",
    "revert_tenant_backfill",
    "run_tenant_backfill",
]
