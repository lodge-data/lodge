"""Downstream policy carried by materialization events."""

from __future__ import annotations

import uuid

import pytest

from backend.models.assets.materialization_policies import AssetMaterializationPolicy
from backend.models.events.domain_events import DomainEvent
from backend.modules.asset_graph.core.downstream_policy import (
    DOWNSTREAM_POLICY_IMMEDIATE,
    DOWNSTREAM_POLICY_MANUAL,
    DOWNSTREAM_POLICY_PIPELINE_DEFERRED,
    should_dispatch_downstreams,
)

pytestmark = pytest.mark.unit


def _event(policy: str | None) -> DomainEvent:
    payload = {} if policy is None else {"downstream_policy": policy}
    return DomainEvent(
        verb="datatable.materialized",
        asset_kind="datatable",
        asset_id=uuid.uuid4(),
        payload=payload,
    )


def test_default_policy_dispatches_immediately() -> None:
    assert should_dispatch_downstreams(_event(None)) is True


def test_pipeline_deferred_and_manual_do_not_dispatch() -> None:
    assert should_dispatch_downstreams(_event(DOWNSTREAM_POLICY_PIPELINE_DEFERRED)) is False
    assert should_dispatch_downstreams(_event(DOWNSTREAM_POLICY_MANUAL)) is False


def test_target_policy_can_block_immediate_event(db_session) -> None:
    db_session.add(
        AssetMaterializationPolicy(
            asset_key="tabular_ontology",
            downstream_policy=DOWNSTREAM_POLICY_MANUAL,
        )
    )
    db_session.commit()

    assert (
        should_dispatch_downstreams(
            _event(None),
            session=db_session,
            target_asset_key="tabular_ontology",
        )
        is False
    )


def test_disabled_target_policy_blocks_dispatch(db_session) -> None:
    db_session.add(
        AssetMaterializationPolicy(
            asset_key="entities",
            enabled=False,
            downstream_policy=DOWNSTREAM_POLICY_IMMEDIATE,
        )
    )
    db_session.commit()

    assert (
        should_dispatch_downstreams(
            _event(None),
            session=db_session,
            target_asset_key="entities",
        )
        is False
    )


def test_event_policy_wins_before_target_policy(db_session) -> None:
    db_session.add(
        AssetMaterializationPolicy(
            asset_key="network_mapping",
            downstream_policy=DOWNSTREAM_POLICY_IMMEDIATE,
        )
    )
    db_session.commit()

    assert (
        should_dispatch_downstreams(
            _event(DOWNSTREAM_POLICY_PIPELINE_DEFERRED),
            session=db_session,
            target_asset_key="network_mapping",
        )
        is False
    )
