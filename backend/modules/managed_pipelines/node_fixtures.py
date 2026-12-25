"""Mock outputs so a test scenario can exercise a whole automation.

These are ``unittest.mock`` semantics for automation steps: the node's call
is intercepted, canned output is returned in its place, and NOTHING is
persisted. The node never executes. Any executable step may be mocked --
the slow and costly ones (``agent_run``), the ones that read durable state
the test has no way to set up (``ontology_query``), and the ones with real
outward effects you do not want fired from a test (``notification``,
``external_webhook``).

    "node_fixtures": {
        "agent-qualify":  {"rows": [{"campaign_entity_id": "...", ...}]},
        "query-packets":  {"rows": [{"entity_id": "...", "state": "drafting"}]},
        "notify-founder": {"rows": []}
    }

Every step downstream of a mock runs for real against its output.

Mocking only the row-handoff channel was the original design, and it left a
hole: a step like ``ontology_query`` does not read the handoff at all, it
runs a real query against the store. A scenario could pin the agent feeding
it and still watch the query return zero rows, because the two channels are
different. Mocking is therefore per-node and applies to whatever the node
would have produced, regardless of where it would have gotten it.

The mock output is NOT taken on trust. Two complementary gates run on every
mock, whatever its node type, and together they are what keeps a mock from
passing a test the real node would fail:

* ``validate_downstream_row_handoffs`` -- the SAME gate a real agent's
  output has to pass, over the same typed contracts, unchanged. A mock
  missing a field a downstream consumer requires fails the node
  naming the field, in seconds, instead of after a live agent run. This is
  emphatically not agent-only: ``downstream_action_row_contracts`` counts
  INTERVENING agent hops, so a direct producer -> action edge yields a real
  contract whatever the producer is, and a mocked ``ontology_query`` feeding
  a propose step is checked field by field. Where a producer has no action
  consumer the contract list is empty and this gate is a no-op.
* The role check: the role a mock publishes under must be one its consumers
  actually read. Get that wrong and the consumer matches zero rows,
  "skips", and the scenario reports a PASS for a chain that never ran --
  worse than no test at all. That risk is what previously justified
  restricting mocks to ``agent_run``; checking it directly covers every
  node type instead of banning most of them. Roles come from
  ``node_roles``, which the real runtimes read too, so the check cannot
  drift from the behaviour.

Running only one of them would leave real gaps in both directions: an
agent -> geocode mock has no contracts and would be checked by nothing, and
a query -> propose mock would get the weak check where the strong one was
available.

Two things this deliberately does NOT do:

* It does not sandbox anything downstream. A scenario run is a REAL run:
  mocks replace the mocked nodes' execution, and every step that is NOT
  mocked performs its governed operations, ontology writes, and
  notification/webhook effects for real. Mock the steps whose effects you
  do not want. Whoever can save a test scenario can cause real effects.
* It does not persist. A mock publishes an in-memory row bundle for the run
  it belongs to; it writes no entities, no rows, and no assets, and leaves
  nothing to clean up. A mock that needs to point at a real stored table
  does so by ``asset_id``, which references an existing table and still
  creates nothing.

Mocks apply only to scenario runs, and their rows always come from the
definition's saved scenario -- never from the run's ``input_fingerprints``,
which is caller-writable.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlmodel import Session

import backend.modules.managed_pipelines.runs.state as _run_state
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.agent_task_row_handoff_validation import (
    validate_downstream_row_handoffs,
)
from backend.modules.managed_pipelines.agent_task_runtime_contracts import (
    downstream_action_row_contracts,
    node_input_keys,
)
from backend.modules.managed_pipelines.graph import execution as _execution_graph
from backend.modules.managed_pipelines.node_roles import (
    ONTOLOGY_ENTITIES_ROLE,
    consumed_roles,
    emitted_roles,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.managed_pipelines.test_scenarios import SCENARIO_FINGERPRINT_KEY
from backend.modules.managed_pipelines.typed_io import PRIMITIVE_ASSET_BUNDLE

FIXTURES_KEY = "node_fixtures"


def scenario_node_fixtures(session: Session, run: ManagedPipelineRun) -> dict[str, Any]:
    """Fixtures for this run, read from the definition's SAVED scenario.

    The run fingerprint supplies only which scenario id is in play. The rows
    themselves are re-read from the definition, so rows that can replace a
    node's execution are always ones an admin saved through the validating
    schema. ``input_fingerprints`` is caller-writable, so trusting the copy
    embedded there would let a forged fingerprint skip a governed node on an
    otherwise-live run.
    """
    scenario = (run.input_fingerprints or {}).get(SCENARIO_FINGERPRINT_KEY)
    if not isinstance(scenario, dict):
        return {}
    scenario_id = str(scenario.get("id") or "").strip()
    if not scenario_id:
        return {}
    definition = session.get(ManagedPipelineDefinition, run.definition_id)
    if definition is None:
        return {}
    saved = next(
        (
            item
            for item in definition.test_scenarios or []
            if isinstance(item, dict) and str(item.get("id") or "") == scenario_id
        ),
        None,
    )
    if saved is None:
        return {}
    fixtures = saved.get(FIXTURES_KEY)
    return fixtures if isinstance(fixtures, dict) else {}


def _fixture_for_node(
    session: Session, run: ManagedPipelineRun, node_key: str
) -> dict[str, Any] | None:
    fixture = scenario_node_fixtures(session, run).get(node_key)
    return fixture if isinstance(fixture, dict) else None


def _coerce_uuid(asset_id: str, *, node_key: str) -> uuid.UUID:
    """A mock's table reference has to be a real id before it is looked up."""
    try:
        return uuid.UUID(asset_id)
    except (ValueError, AttributeError, TypeError) as exc:
        raise ManagedPipelineValidationError(
            f"test mock for node {node_key!r} has an asset_id that is not a "
            f"valid id: {asset_id!r}"
        ) from exc


def _fixture_asset_id(fixture: dict[str, Any]) -> str:
    """The stored DataTable a mock points at, if it points at one.

    A mock normally carries its rows inline. ``asset_id`` is the escape
    hatch for standing in for a node whose real output is a materialized
    table reference: consumers hydrate it through ``upstream_rows`` exactly
    as they would the real thing. It references an existing table and
    creates nothing, so it is still a mock, not a fixture that persists.
    """
    return str(fixture.get("asset_id") or "").strip()


def _fixture_rows(fixture: dict[str, Any], *, node_key: str) -> list[dict[str, Any]]:
    rows = fixture.get("rows")
    if _fixture_asset_id(fixture):
        if rows is not None:
            # Both would mean one of them is silently ignored, and the author
            # would have no way to tell which.
            raise ManagedPipelineValidationError(
                f"test mock for node {node_key!r} sets both rows and asset_id; "
                "provide inline rows OR a stored table reference, not both"
            )
        # A datatable-reference mock supplies its rows by reference.
        return []
    if not isinstance(rows, list):
        raise ManagedPipelineValidationError(
            f"test mock for node {node_key!r} must provide a rows list "
            "(use an empty list for a step that emits no rows, or asset_id "
            "to point at a stored table)"
        )
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ManagedPipelineValidationError(
                f"test mock for node {node_key!r} row {index} must be an object"
            )
    return rows


def _fixture_output_role(
    definition_node: _execution_graph.ExecutionNode,
    fixture: dict[str, Any],
    contracts: list[dict[str, Any]],
    consumer_roles: Optional[frozenset[str]],
) -> str:
    """The role downstream nodes will look for on the mocked output.

    Explicit mock role wins, then the role a REAL node of this type would
    have published under (``node_roles``, which for ``agent_run`` is the
    node's declared ``row_output_role`` -- the previous behaviour, unchanged
    -- and for every other type is the literal its runtime emits), then
    whatever the first consumer reads. The final fallback is the
    codebase-wide default row role rather than an invented one: a role no
    consumer reads would make the consumer skip on zero rows and the scenario
    report a pass for a chain that never ran.
    """
    explicit = str(fixture.get("role") or "").strip()
    if explicit:
        return explicit
    real = emitted_roles(definition_node.node_type, definition_node.config)
    if real:
        # A node with several outputs is only correctly mocked by standing in
        # for the one its consumer reads: a node may emit more than one
        # runs and the entities it created, and a consumer wired to the
        # second would match zero rows against the first.
        if consumer_roles is not None:
            preferred = next((role for role in real if role in consumer_roles), None)
            if preferred:
                return preferred
        return real[0]
    for contract in contracts:
        role = str(contract.get("input_role") or "").strip()
        if role:
            return role
    return ONTOLOGY_ENTITIES_ROLE


def _fixture_output_assets(
    *,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    fixture: dict[str, Any],
    rows: list[dict[str, Any]],
    contracts: list[dict[str, Any]],
    consumer_roles: Optional[frozenset[str]],
    asset_id: str,
) -> list[dict[str, Any]]:
    """The mock as an output asset, in the shape a real node emits.

    Same asset_kind/role/rows/row_count keys the real runtimes produce, so
    downstream consumers hydrate it without knowing it was mocked, and so
    the real handoff validator can check it unchanged. ``source`` marks the
    substitution for the audit trail.

    An ``asset_id`` mock emits the datatable-reference shape instead, which
    ``upstream_rows`` hydrates from the stored table -- the shape every
    materialized function output really has.
    """
    role = _fixture_output_role(definition_node, fixture, contracts, consumer_roles)
    display_name = str(fixture.get("display_name") or f"{definition_node.node_key} test mock")
    if asset_id:
        return [
            {
                "asset_kind": AssetKind.DATATABLE.value,
                "asset_id": asset_id,
                "role": role,
                "display_name": display_name,
                "run_node_id": str(run_node.id),
                "materialized": True,
                "source": "test_scenario_fixture",
            }
        ]
    return [
        {
            "asset_kind": PRIMITIVE_ASSET_BUNDLE,
            "asset_id": None,
            "role": role,
            "display_name": display_name,
            "rows": rows,
            "row_count": len(rows),
            "run_node_id": str(run_node.id),
            "materialized": False,
            "source": "test_scenario_fixture",
        }
    ]


def _upstream_input_assets(
    definition_node: _execution_graph.ExecutionNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
) -> list[dict[str, Any]]:
    """Inline row bundles this node's dependencies produced.

    Only consulted for identity continuity, which applies when the fixtured
    agent's own upstream is another agent; the validator ignores these
    otherwise.
    """
    assets: list[dict[str, Any]] = []
    for dep in definition_node.dependencies or []:
        dep_key = str(dep.get("node_key") or "").strip()
        upstream = run_nodes.get(dep_key) if dep_key else None
        if upstream is None:
            continue
        assets.extend(
            asset for asset in (upstream.output_assets or []) if isinstance(asset, dict)
        )
    return assets


def _consumers(
    definition_node: _execution_graph.ExecutionNode,
    ordered_nodes: list[_execution_graph.ExecutionNode],
) -> list[_execution_graph.ExecutionNode]:
    """Nodes that will read this node's output.

    Inverts ``node_input_keys`` -- the single definition of the edge rule,
    which ``upstream_rows`` walks forwards to hydrate. Restating the rule
    here instead would let this check disagree with the hydration it exists
    to predict the moment the rule gains a case.
    """
    key = definition_node.node_key
    return [
        node
        for node in ordered_nodes
        if node.node_key != key and key in node_input_keys(node)
    ]


def _consumer_filtered_roles(
    consumers: list[_execution_graph.ExecutionNode],
) -> Optional[frozenset[str]]:
    """Roles the consumers filter on, or None if any reads everything.

    ``None`` also covers "no consumers": nothing can fail to match.
    """
    if not consumers:
        return None
    wanted: set[str] = set()
    for consumer in consumers:
        roles = consumed_roles(consumer.node_type, consumer.config)
        if roles is None:
            return None
        wanted |= roles
    return frozenset(wanted)


def _validate_mock_role_is_read(
    *,
    definition_node: _execution_graph.ExecutionNode,
    consumers: list[_execution_graph.ExecutionNode],
    role: str,
) -> None:
    """Fail a mock whose output no consumer would ever match.

    This is the check the ``agent_run``-only restriction used to stand in
    for. A mock publishing under a role its consumers do not read makes
    every consumer match zero rows and "skip", and a scenario whose steps
    all skipped still reports its assertions as passing -- a green test for
    a chain that never ran. Failing here, naming the roles the consumers
    actually read, turns that silent false pass into an actionable error.

    A node with no consumers cannot mismatch, and a consumer that reads
    every role (all types except propose/execute/report) always matches.
    """
    if not consumers:
        return
    mismatched: list[str] = []
    for consumer in consumers:
        roles = consumed_roles(consumer.node_type, consumer.config)
        if roles is None or role in roles:
            return
        mismatched.append(f"{consumer.node_key!r} reads {sorted(roles)}")
    raise ManagedPipelineValidationError(
        f"test mock for node {definition_node.node_key!r} publishes role {role!r}, "
        f"which no consumer reads ({'; '.join(mismatched)}). Downstream steps would "
        "match zero rows and skip, and the test would pass without running the chain. "
        "Set the mock's 'role' to one the consumer reads, or fix the consumer's "
        "upstream_output_role."
    )


def apply_node_fixture(
    session: Session,
    *,
    project: Project,
    run: ManagedPipelineRun,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    ordered_nodes: list[_execution_graph.ExecutionNode],
    now: datetime,
) -> bool:
    """Publish a mock instead of executing the node. True when one applied.

    Raises ``ManagedPipelineValidationError`` when the mock would not
    satisfy a downstream contract, or would publish under a role no
    consumer reads; the caller turns that into a node failure naming the
    field or the role, which is the finding the test exists to produce.
    """
    fixture = _fixture_for_node(session, run, definition_node.node_key)
    if fixture is None:
        return False
    asset_id = _fixture_asset_id(fixture)
    rows = _fixture_rows(fixture, node_key=definition_node.node_key)
    consumers = _consumers(definition_node, ordered_nodes)
    consumer_roles = _consumer_filtered_roles(consumers)
    # Typed contracts are NOT agent-only: _agent_hops_to_consumer returns 0 for
    # a direct producer -> action edge whatever the producer's type, so a mocked
    # ontology_query feeding a downstream consumer has real required fields to
    # check. Deriving them only for agent_run would apply the weak role check
    # exactly where the strong field-level one was available. An empty result is
    # the natural no-op for producers with no action consumer.
    contracts = downstream_action_row_contracts(
        session,
        project=project,
        agent_node=definition_node,
        run_node=run_node,
    )
    output_assets = _fixture_output_assets(
        definition_node=definition_node,
        run_node=run_node,
        fixture=fixture,
        rows=rows,
        contracts=contracts,
        consumer_roles=consumer_roles,
        asset_id=asset_id,
    )
    # Both gates always run; they are complementary, not alternatives. The
    # handoff gate checks field-level shape and covers nothing when there are
    # no contracts; the role check covers "does this land where anything
    # looks", which no contract expresses. Running only one of them leaves
    # agent -> geocode (no contracts) validated by nothing at all.
    validate_downstream_row_handoffs(
        contracts,
        output_assets,
        _upstream_input_assets(definition_node, run_nodes),
    )
    _validate_mock_role_is_read(
        definition_node=definition_node,
        consumers=consumers,
        role=str(output_assets[0].get("role") or ""),
    )
    row_count = len(rows)
    if asset_id:
        # A referenced table's rows are real rows, so the row_count metric has
        # to report them rather than the zero an inline-less mock would give.
        # Read the stored count the materialization runtime publishes instead
        # of hydrating: the table is unbounded (MAX_FIXTURE_ROWS caps inline
        # rows only), and the consumer hydrates it again moments later, so
        # counting by reading would pull every row twice for one integer.
        table = session.get(DataTable, _coerce_uuid(asset_id, node_key=definition_node.node_key))
        # Same project/tenant guard, with the same NULL-tenant allowance, that
        # upstream_rows._datatable_rows applies when the CONSUMER hydrates this
        # table. Defense in depth rather than the only guard -- but it has to
        # agree with the reader, or a mock could pass here and fail there.
        if (
            table is None
            or table.project_id != project.id
            or (table.tenant_id is not None and table.tenant_id != project.tenant_id)
        ):
            raise ManagedPipelineValidationError(
                f"test mock for node {definition_node.node_key!r} references table "
                f"{asset_id!r}, which is not readable in this project"
            )
        row_count = int(table.row_count or 0)
        output_assets[0]["row_count"] = row_count
    _run_state.mark_node_succeeded(
        run_node,
        now=now,
        counts={
            "phase": "test_fixture",
            "phase_label": "Substituted by test mock",
            "row_count": row_count,
            # Read by the scenario verdict so a passing run always discloses
            # which steps were mocked rather than executed.
            "mocked": True,
            "fixture_satisfies_contracts": [
                str(contract.get("consumer_node_key") or "") for contract in contracts
            ],
        },
        output_assets=output_assets,
    )
    run_node.input_fingerprints = {
        **(run_node.input_fingerprints or {}),
        "test_fixture": True,
    }
    session.add(run_node)
    return True


__all__ = [
    "FIXTURES_KEY",
    "apply_node_fixture",
    "scenario_node_fixtures",
]
