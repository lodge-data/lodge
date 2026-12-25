"""The in-order merge path agrees with a full fold and costs the same at any mention count."""

from __future__ import annotations

import random
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.ontology.registry.mention_fold import fold_context, fold_properties
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_ledger import reconcile as reconcile_module
from backend.modules.ontology.entity_ledger.mentions import contribution_mention
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.source_entities.contributions import (
    project_source_entity_contribution,
    upsert_source_entity_contribution,
)
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.integration.misc.test_rebuild_compare import _compare

pytestmark = pytest.mark.integration

_NAMES = ["city", "rank", "phone", "note", "tier"]
_VALUES = ["Madison", "Verona", 1, 2, "", "x", 0]


def _envelope(session: Session, project: Project):
    return start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="tabular_projector:test",
        write_scope="tabular_projector:test",
    )[1]


def _upsert(session, project, envelope, entity_type, key, properties, context, name=None):
    return upsert_source_entity_contribution(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        contribution_key=key,
        extractor_id="tabular_projector",
        entity_type=entity_type,
        entity_name=name or f"Hub {key}",
        entity_properties=properties,
        evidence_text=context,
        evidence_locator=None,
        projection_envelope=envelope,
    )


def test_random_orders_and_times_equal_one_full_fold(
    db_session: Session, project: Project, member: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    full_folds = 0
    original = reconcile_module.load_mentions

    def counting(*args, **kwargs):
        nonlocal full_folds
        full_folds += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(reconcile_module, "load_mentions", counting)
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    in_order_merges = 0
    for trial in range(14):
        rng = random.Random(trial)
        envelope = _envelope(db_session, project)
        entity_type = f"hub_{trial}"
        contributions = []
        offsets = rng.sample(range(1, 500), 5)
        for index in range(5):
            properties = {
                name: rng.choice(_VALUES) for name in rng.sample(_NAMES, rng.randint(1, 4))
            }
            row = _upsert(
                db_session, project, envelope, entity_type, f"m{index}", properties, f"c{index}"
            )
            row.created_at = base + timedelta(seconds=offsets[index])
            db_session.add(row)
            contributions.append(row)
        db_session.flush()
        order = list(range(5))
        rng.shuffle(order)
        entity: Entity | None = None
        newest = None
        with _as(project, member):
            for index in order:
                key = contribution_mention(contributions[index]).order
                in_order_merges += int(entity is not None and newest is not None and key > newest)
                newest = key if newest is None else max(newest, key)
                entity = project_source_entity_contribution(
                    db_session,
                    contribution=contributions[index],
                    merge_with_entity_id=entity.id if entity else None,
                    force_create=entity is None,
                    projection_envelope=envelope,
                ).entity
        assert entity is not None
        db_session.refresh(entity)
        mentions = [contribution_mention(row) for row in contributions]
        expected = fold_properties(mentions)
        assert {k: v for k, v in entity.properties.items()} == expected, (trial, order)
        assert entity.context_summary == fold_context(mentions), (trial, order)
    assert in_order_merges > 10
    assert full_folds > 5
    report = _compare(db_session, project, batch_size=7)
    assert report.ok, report.as_dict()
    assert report.origins["contributions"] == 14


def test_the_in_order_merge_costs_the_same_with_two_thousand_mentions(
    db_session: Session, project: Project, member: User
) -> None:
    envelope = _envelope(db_session, project)
    total = 2000
    contributions = [
        _upsert(
            db_session,
            project,
            envelope,
            "hub",
            f"m{i}",
            {"rank": i + 1, "tag": "x"},
            f"ctx {i}",
            "Hub",
        )
        for i in range(total)
    ]
    db_session.flush()
    connection = db_session.connection()
    statements = 0

    def count(*_args, **_kwargs) -> None:
        nonlocal statements
        statements += 1

    entity: Entity | None = None
    per_merge: list[int] = []
    event.listen(connection, "before_cursor_execute", count)
    try:
        with _as(project, member):
            for row in contributions:
                before = statements
                entity = project_source_entity_contribution(
                    db_session,
                    contribution=row,
                    merge_with_entity_id=entity.id if entity else None,
                    force_create=entity is None,
                    projection_envelope=envelope,
                ).entity
                per_merge.append(statements - before)
    finally:
        event.remove(connection, "before_cursor_execute", count)
    steady = per_merge[10:]
    # Constant per merge: one statement count dominates, a stray extra query is rare
    # (a created_at tie sends one merge down the full fold), and the cost does not
    # drift upward with the mention count.
    mode = max(set(steady), key=steady.count)
    assert all(count in (mode, mode + 1) for count in steady), sorted(set(steady))
    assert sum(count != mode for count in steady) <= 5
    half = len(steady) // 2
    assert sum(steady[half:]) / (len(steady) - half) - sum(steady[:half]) / half < 0.05
    assert entity is not None
    db_session.refresh(entity)
    assert (
        db_session.execute(
            text("SELECT 1 FROM pg_indexes WHERE indexname = 'ix_oec_canonical_created'")
        ).scalar_one()
        == 1
    )
    assert entity.mention_count == total
    assert entity.properties["rank"] == 1
    assert entity.context_summary.count(" | ") == total - 1
