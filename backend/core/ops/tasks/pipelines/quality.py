"""Scheduled data quality evaluation.

Iterates enabled ``data_quality_rules`` rows that are due for their
normal cadence or due for a retry after an evaluator error. Each call
is independently fail-isolated inside the evaluator — a broken
rule lands as ``error`` outcome and the loop keeps going.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from croniter import croniter  # type: ignore[import-untyped]
from sqlmodel import Session

from backend.config import settings
from backend.core.ops.audit_log import record_event
from backend.models.operations.quality_runs import QualityRun
from backend.models.tables.data_quality_rules import DataQualityRule
from backend.modules.quality import evaluate_rule, list_due_rules_for_tenant

logger = logging.getLogger(__name__)

# Cap to keep one tick bounded — if a tenant has thousands of rules
# the scheduler stays responsive and the next tick picks up the
# remainder. Typical tenant has a handful per table.
_MAX_RULES_PER_RUN = 2000
_INITIAL_RETRY_DELAY = timedelta(minutes=5)
_MAX_RETRY_DELAY = timedelta(hours=6)


def _next_cron_run(cron: str, now: datetime) -> datetime:
    try:
        it = croniter(cron, now)
    except Exception:
        logger.warning(
            "Invalid quality rule cron %r; falling back to global cadence %r",
            cron,
            settings.scheduled_quality_eval_cron,
        )
        it = croniter(settings.scheduled_quality_eval_cron, now)
    nxt = it.get_next(datetime)
    if nxt.tzinfo is None:
        nxt = nxt.replace(tzinfo=timezone.utc)
    return nxt


def _retry_delay(retry_count: int) -> timedelta:
    seconds = _INITIAL_RETRY_DELAY.total_seconds() * (2 ** max(retry_count - 1, 0))
    return timedelta(seconds=min(seconds, _MAX_RETRY_DELAY.total_seconds()))


def _update_schedule(rule: DataQualityRule, run: QualityRun, *, now: datetime) -> None:
    rule.last_scheduled_run_at = now
    rule.next_scheduled_run_at = _next_cron_run(
        rule.schedule_cron or settings.scheduled_quality_eval_cron,
        now,
    )
    if run.outcome == "error":
        rule.retry_count += 1
        rule.next_retry_at = now + _retry_delay(rule.retry_count)
    else:
        rule.retry_count = 0
        rule.next_retry_at = None


def _dispatch_quality_alert(session: Session, run: QualityRun) -> None:
    if run.outcome not in {"fail", "error"}:
        return
    try:
        from backend.modules.alerting import compute_fingerprint, dispatch_alert
        from backend.modules.alerting.http_poster import default_poster
        from backend.modules.alerting.service import SEVERITY_CRITICAL, SEVERITY_WARNING

        severity = SEVERITY_CRITICAL if run.outcome == "error" else SEVERITY_WARNING
        fingerprint = compute_fingerprint(
            f"quality_rule:{run.rule_id or run.asset_id}:{run.outcome}",
            run.message,
        )
        dispatch_alert(
            session,
            severity=severity,
            title=f"Data quality rule {run.outcome}: {run.rule_name}",
            message=(run.message or f"{run.rule_name} produced {run.outcome}")[:500],
            fingerprint=fingerprint,
            poster=default_poster(),
            tenant_id=run.tenant_id,
            details={
                "rule_id": str(run.rule_id) if run.rule_id else None,
                "rule_name": run.rule_name,
                "rule_type": run.rule_type,
                "asset_kind": run.asset_kind,
                "asset_id": str(run.asset_id),
                "tenant_id": str(run.tenant_id) if run.tenant_id else None,
                "outcome": run.outcome,
            },
        )
    except Exception:
        logger.exception(
            "Failed to dispatch quality alert for rule=%s run=%s",
            run.rule_id,
            run.id,
        )


def run_scheduled_quality_eval(session: Session) -> None:
    now = datetime.now(timezone.utc)
    rules = list_due_rules_for_tenant(
        session,
        now=now,
        include_all_tenants=True,
        limit=_MAX_RULES_PER_RUN,
    )
    ran = 0
    failed = 0
    alerted = 0
    retrying = 0
    for rule in rules:
        try:
            run = evaluate_rule(session, rule, ran_at=now)
            _update_schedule(rule, run, now=now)
            if run.outcome == "error":
                failed += 1
                retrying += 1
            if run.outcome in {"fail", "error"}:
                _dispatch_quality_alert(session, run)
                alerted += 1
            ran += 1
        except Exception:  # noqa: BLE001
            logger.exception("quality scheduler failed for rule=%s", rule.id)
            failed += 1
    session.commit()

    logger.info(
        "Scheduled quality eval: rules=%d ran=%d failed=%d",
        len(rules),
        ran,
        failed,
    )
    record_event(
        session=session,
        event_type="quality.eval.scheduled",
        actor=None,
        actor_email="scheduler",
        details={
            "rules": len(rules),
            "ran": ran,
            "failed": failed,
            "alerted": alerted,
            "retrying": retrying,
        },
    )
