"""Seed a firing, an escalation and an occupancy that a human can look at.

The geographic alert surfaces -- the severity halo, the off-map chip, the
geofence ring and its occupancy -- are merged and have never been seen working.
This produces the state they draw from, on a real project, through the same
services the HTTP routes and the agent tool call, so what appears on the map is
something the product can actually produce rather than something a script
arranged for it.

WHY IT DOES NOT CONSTRUCT ROWS. A seeded shape production cannot produce pins a
state the system never has: the fixtures that wrote ``geo_x`` straight onto
projection nodes passed for months and described a projection whose coordinates
no placement explained. Everything here goes through ``create_operation_type``,
the agent's own ``create_rule``, ``evaluate_rule``, ``execute_operation_run``,
``create_geofence`` and ``sweep_geofence_occupancies``. If one of those refuses,
that refusal is the finding, and this script stops and says so rather than
reaching past it.

EVERY SEVERITY ABOVE INFO IS REACHED BY ESCALATION. All three rules declare
``info``. The warning comes from a run parked in ``pending_approval`` and the
critical from a run that FAILED, which is what ``severity.effective_severity``
computes; a rule declaring ``critical`` would paint the same halo without
exercising a line of that logic.

THE CONSTRAINT THAT DECIDES WHAT CAN FIRE AT ALL, and it is not obvious:

    create_operation_type -> _validate_action_host_stratum: an operation may
    only target an OPERATIONAL-stratum entity type.
    create_rule           -> rule.entity_type must equal the operation type's
    target_entity_type.

So a rule can only ever fire on an operational-stratum entity. WHICH TYPES
THOSE ARE IS A PER-PROJECT FACT, and guessing it is how this docstring was
wrong once already: it asserted that a ``facility`` is world stratum because
facilities are real-world things, and in the review project ``facility`` is
operational and geo-bound while ``delivery_vehicle`` is operational WITHOUT the
config that lets an operation be defined on it. Both readings are defensible
modelling; neither is knowable from here. The preflight reports it per type and
this file asserts nothing about any particular one.

Usage:
    uv run python -m backend.scripts.seeds.seed_geo_alert_demo --project-id <uuid>
    uv run python -m backend.scripts.seeds.seed_geo_alert_demo --project-id <uuid> --report-only
    uv run python -m backend.scripts.seeds.seed_geo_alert_demo --project-id <uuid> --emit-live-state
    uv run python -m backend.scripts.seeds.seed_geo_alert_demo --project-id <uuid> --emit-live-incident
"""

from __future__ import annotations

import argparse
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from sqlmodel import Session, col, select

# IMPORT ORDER IS LOAD-BEARING, and this is the only ordering that works.
# ``registry.core`` -> ``registry.common`` -> ``modules.ontology`` -> ... ->
# back to ``registry.core``, which is still half-initialized. Entering the
# cycle at ``modules.ontology`` lets that chain complete before anything asks
# the registry for a name, so the package import below resolves. Importing the
# registry first -- at module scope or lazily inside a function -- raises "cannot import name
# create_entity ... most likely due to a circular import".
import backend.modules.ontology  # noqa: F401 -- enter the cycle from this end
from backend.core.auth.base import AuthUser
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.ontology.registry.core import create_entity
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.geofence_occupancies import GeofenceOccupancy
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.operational_rules import OperationalRule, OperationalRuleFiring
from backend.models.projects.projects import Project
from backend.models.registry import register_models
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine

# One vehicle inside the fence and on the map, one with no coordinates at all.
# The second is not decoration: the off-map chip counts firings whose entity has
# no placement, and with every alert placed it has nothing to report and cannot
# be told from a chip that is broken.
PLACED_VEHICLE = "Seed Truck (placed)"
UNPLACED_VEHICLE = "Seed Truck (no position)"

# Golden, Colorado. Chosen because the terrain there is what made the elevation
# work necessary -- 174 m of relief across a viewport -- so a halo drawn here
# also shows whether the mark is sitting on the ground.
PLACED_LON, PLACED_LAT = -105.2211, 39.7555

# A ring around that point, wide enough to hold it with margin and small enough
# that an operator can see both edges at city zoom.
FENCE_RING = [
    (PLACED_LON - 0.05, PLACED_LAT - 0.05),
    (PLACED_LON + 0.05, PLACED_LAT - 0.05),
    (PLACED_LON + 0.05, PLACED_LAT + 0.05),
    (PLACED_LON - 0.05, PLACED_LAT + 0.05),
    (PLACED_LON - 0.05, PLACED_LAT - 0.05),
]

LAT_PROPERTY, LON_PROPERTY = "latitude", "longitude"


@dataclass
class SeedReport:
    """What the run found and did, printed at the end and nowhere else."""

    notes: list[str] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)

    def note(self, message: str) -> None:
        self.notes.append(message)
        print(f"  {message}")

    def block(self, message: str) -> None:
        self.blocked.append(message)
        print(f"  BLOCKED: {message}")


def _operational_types(session: Session, project: Project) -> list[EntityTypeDefinition]:
    return list(
        session.exec(
            select(EntityTypeDefinition)
            .where(col(EntityTypeDefinition.project_id) == project.id)
            .where(col(EntityTypeDefinition.project_branch_id).is_(None))
            .order_by(col(EntityTypeDefinition.name))
        )
    )


def preflight(
    session: Session, project: Project, report: SeedReport
) -> EntityTypeDefinition | None:
    """Report what can host a firing, and return the type this run will use.

    Printed rather than assumed because the answer decides whether the thing
    the map is supposed to show is reachable at all. A type that is world
    stratum cannot host an operation, so no rule can fire on it -- which is the
    answer for every ``facility`` in every project, and is worth seeing stated
    beside the types that CAN.
    """

    types = _operational_types(session, project)
    if not types:
        report.block("this project has no entity type definitions at all")
        return None

    print("\nEntity types, and whether a rule can fire on one:")
    operational: list[EntityTypeDefinition] = []
    for row in types:
        # TWO requirements, and the second one is the one nobody expects.
        # Operational STRATUM decides whether an operation may target the type
        # at all; operational_config.enabled plus a state machine decides
        # whether one can be defined. A type that passes the first and fails
        # the second reports "is not operational" while its stratum column
        # plainly says operational, which is a confusing enough sentence to be
        # worth pre-empting here.
        stratum_ok = row.stratum == STRATUM_OPERATIONAL
        configured = bool((row.operational_config or {}).get("enabled"))
        bound = bool(row.geo_binding)
        if not stratum_ok:
            marker = "world stratum, cannot host an operation"
        elif not configured:
            marker = "operational stratum BUT operational_config.enabled is not set"
        else:
            marker = "can fire"
        print(f"  {row.name:<28} {row.stratum:<12} {marker}{'  [geo-bound]' if bound else ''}")
        if stratum_ok and configured:
            operational.append(row)

    if not operational:
        report.block(
            "no type in this project can host an operation, so no rule can fire anywhere "
            "in it. A type needs BOTH operational stratum and operational_config.enabled "
            "with initial_state and states; the column above says which half each type is "
            "missing. Enable one on a type whose entities can be placed, then re-run"
        )
        return None

    # Prefer one that is already geo-bound: its entities can be placed, which
    # is what the halo needs. A bound type also means this script does not have
    # to change the project's schema to produce the state.
    for row in operational:
        if row.geo_binding:
            report.note(f"using {row.name!r} (operational, already geo-bound)")
            return row
    chosen = operational[0]
    report.note(
        f"using {chosen.name!r} (operational, NOT geo-bound -- placements are impossible "
        "for it until an operator binds latitude/longitude on the type)"
    )
    return chosen


def _auth_user(session: Session, project: Project) -> AuthUser:
    """The project's owner, as the agent tool would see them.

    A real user rather than a synthetic one: ``create_rule`` proves write
    access before it writes, and a caller that cannot pass that proof is a
    caller whose rule the product would never have accepted.
    """

    owner = session.get(User, project.owner_id)
    if owner is None:  # pragma: no cover - a project always has an owner
        raise SystemExit(f"project {project.id} has no owner to act as")
    return AuthUser(
        user_id=str(owner.id),
        email=owner.email,
        display_name=owner.display_name,
        is_admin=True,
        tenant_id=project.tenant_id,
    )


def _existing(session: Session, project: Project, entity_type: str, name: str) -> Entity | None:
    return session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.entity_type) == entity_type)
        .where(col(Entity.canonical_name) == name)
        .where(col(Entity.archived_at).is_(None))
    ).first()


def ensure_vehicle(
    session: Session,
    *,
    project: Project,
    entity_type: str,
    name: str,
    coordinates: tuple[float, float] | None,
    actor_id: uuid.UUID,
) -> Entity:
    """One alert target, created the way the product creates an entity.

    Under a projection envelope through ``registry.create_entity``, because
    every production graph row carries the run and projector that produced it
    and a row without them is one the provenance contract forbids.
    """

    from backend.modules.assets import AssetKind
    from backend.modules.ontology.projection.contract import (
        REVIEW_STATUS_MANUAL_ASSERTED,
        complete_projection_run,
        start_projection_run,
    )

    found = _existing(session, project, entity_type, name)
    if found is not None:
        return found

    properties: dict[str, Any] = {}
    if coordinates is not None:
        properties = {LON_PROPERTY: coordinates[0], LAT_PROPERTY: coordinates[1]}
    seed_id = uuid.uuid4()
    run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=seed_id,
        trigger_kind="geo_alert_seed",
        projector_id="geo_alert_seed",
        write_scope=f"geo_alert_seed:{seed_id}",
        actor_id=actor_id,
        review_status=REVIEW_STATUS_MANUAL_ASSERTED,
        metadata={"seed": name},
    )
    entity = create_entity(
        session,
        project.id,
        entity_type,
        name,
        properties=properties,
        projection_envelope=envelope,
    )
    complete_projection_run(session, run, metadata={"entity_id": str(entity.id)})
    return entity


def ensure_operation_type(
    session: Session,
    *,
    project: Project,
    name: str,
    target_entity_type: str,
    actor_id: uuid.UUID,
    approval_policy: dict[str, Any],
    execution_adapter: str = "noop",
    adapter_config: dict[str, Any] | None = None,
) -> OntologyOperationTypeDefinition:
    from backend.modules.ontology.operations.operation_types import create_operation_type

    found = session.exec(
        select(OntologyOperationTypeDefinition)
        .where(col(OntologyOperationTypeDefinition.project_id) == project.id)
        .where(col(OntologyOperationTypeDefinition.name) == name)
    ).first()
    if found is not None:
        return found
    return create_operation_type(
        session,
        project=project,
        name=name,
        display_name=name.replace("_", " ").title(),
        target_entity_type=target_entity_type,
        approval_policy=approval_policy,
        execution_adapter=execution_adapter,
        adapter_config=adapter_config or {},
        actor_id=actor_id,
    )


def ensure_rule(
    control: Any,
    *,
    session: Session,
    project: Project,
    name: str,
    entity_type: str,
    operation_type_id: uuid.UUID,
) -> OperationalRule:
    """Author one rule through the agent's own tool.

    ``_create_rule`` rather than a public method because the tool dispatches by
    action name -- ``control_tool`` maps "create_rule" onto it -- so this IS
    the entry point the agent reaches, not a private shortcut around one.

    Declared ``info`` on purpose. Every severity above that has to be reached
    by escalation, or the halo proves only that a colour can be written down.
    """

    found = session.exec(
        select(OperationalRule)
        .where(col(OperationalRule.project_id) == project.id)
        .where(col(OperationalRule.name) == name)
        .where(col(OperationalRule.archived_at).is_(None))
    ).first()
    if found is not None:
        return found

    result = control._create_rule(
        {
            "name": name,
            "entity_type": entity_type,
            "operation_type_id": str(operation_type_id),
            "trigger_kind": "schedule",
            # The key is ``schedule``, not ``cron``: the authoring validator
            # names the required keys and rejects a rule that omits them, so a
            # bad trigger is caught here rather than by a sweep that silently
            # never runs.
            "trigger_config": {"schedule": "0 * * * *", "timezone": "UTC"},
            "severity": "info",
            "effect_kind": "propose_operation",
        }
    )
    if not result.get("ok"):
        raise SystemExit(f"the agent refused to author {name!r}: {result.get('error')}")
    rule = session.exec(
        select(OperationalRule)
        .where(col(OperationalRule.project_id) == project.id)
        .where(col(OperationalRule.name) == name)
    ).one()
    return rule


def fire(
    session: Session,
    *,
    rule: OperationalRule,
    entity: Entity,
    actor_id: uuid.UUID,
    occurrence_key: str,
) -> OperationalRuleFiring | None:
    """Fire one rule for one entity, through the evaluator the sweeps use.

    Returns None when the occurrence was already claimed, which is what makes
    this script safe to run twice: the second run finds every key claimed and
    writes nothing.
    """

    from backend.modules.ontology.rules.evaluate import evaluate_rule

    evaluation = evaluate_rule(
        session,
        rule=rule,
        entity=entity,
        occurrence_key=occurrence_key,
        actor_id=actor_id,
    )
    if evaluation.firing_id is None:
        return None
    return session.get(OperationalRuleFiring, evaluation.firing_id)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True)
    parser.add_argument(
        "--report-only",
        action="store_true",
        help="print what can and cannot fire, and write nothing",
    )
    parser.add_argument(
        "--emit-live-state",
        action="store_true",
        help=(
            "toggle the placed seed object's operational state through the real "
            "transition service, commit it, and exit; use while watching live mode"
        ),
    )
    parser.add_argument(
        "--emit-live-incident",
        action="store_true",
        help=(
            "fire the placed seed object's info rule with a fresh occurrence, "
            "commit it, and exit; use while watching the live incident lane"
        ),
    )
    args = parser.parse_args()
    if args.emit_live_state and args.emit_live_incident:
        parser.error("choose only one live seed action")
    project_id = uuid.UUID(args.project_id)

    # Every model registered before the first query. The projection-run table
    # has a foreign key into asset_materializations, and a mapper configured
    # without that table raises NoReferencedTableError on the first flush --
    # a failure that reads as a schema problem and is an import-order one.
    register_models()

    engine = create_ontology_cli_engine()
    report = SeedReport()
    with Session(engine) as session:
        project = session.get(Project, project_id)
        if project is None:
            raise SystemExit(f"project {project_id} not found")
        print(f"Project {project.name!r} ({project.id})")

        entity_type = preflight(session, project, report)
        if entity_type is None or args.report_only:
            _summarize(session, project, report)
            return

        actor = _auth_user(session, project)
        actor_id = uuid.UUID(actor.user_id)

        if args.emit_live_state:
            _emit_live_state(
                session,
                project=project,
                entity_type=entity_type,
                actor_id=actor_id,
                report=report,
            )
            session.commit()
            _summarize(session, project, report)
            return
        if args.emit_live_incident:
            _emit_live_incident(
                session,
                project=project,
                entity_type=entity_type,
                actor_id=actor_id,
                report=report,
            )
            session.commit()
            _summarize(session, project, report)
            return

        print("\nSeeding:")
        placed = ensure_vehicle(
            session,
            project=project,
            entity_type=entity_type.name,
            name=PLACED_VEHICLE,
            coordinates=(PLACED_LON, PLACED_LAT),
            actor_id=actor_id,
        )
        unplaced = ensure_vehicle(
            session,
            project=project,
            entity_type=entity_type.name,
            name=UNPLACED_VEHICLE,
            coordinates=None,
            actor_id=actor_id,
        )
        session.flush()
        report.note(f"targets: {placed.canonical_name!r} placed, {unplaced.canonical_name!r} not")

        # Three operation types, one per severity path.
        auto = ensure_operation_type(
            session,
            project=project,
            name="seed_alert_auto",
            target_entity_type=entity_type.name,
            actor_id=actor_id,
            # BOTH keys: auto execution is allowed only when approval is not
            # required AND auto execute is permitted, so setting one alone
            # leaves the run parked and every severity comes out the same.
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
        )
        blocked = ensure_operation_type(
            session,
            project=project,
            name="seed_alert_needs_approval",
            target_entity_type=entity_type.name,
            actor_id=actor_id,
            approval_policy={"requires_approval": True},
        )
        # A webhook adapter whose subscription is not there. This is not a
        # contrived failure: it is exactly what production does the moment
        # somebody deletes or disables a webhook a rule was built on, and the
        # type validator deliberately does not resolve the id at definition
        # time, so the operation type is as valid as any other.
        breaking = ensure_operation_type(
            session,
            project=project,
            name="seed_alert_broken_webhook",
            target_entity_type=entity_type.name,
            actor_id=actor_id,
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
            execution_adapter="webhook",
            adapter_config={"webhook_subscription_id": str(uuid.uuid4())},
        )
        session.flush()

        from backend.core.agent.ontology_workspace.control_tool import (
            OntologyWorkspaceControlTool,
        )

        # The agent records every mutation against a workspace, so the tool
        # needs one. Looked up rather than created: a workspace is an operator's
        # object with a name they chose, and inventing one would put a row in
        # their project that nobody asked for.
        workspace = session.exec(
            select(OntologyWorkspace)
            .where(col(OntologyWorkspace.project_id) == project.id)
            .order_by(col(OntologyWorkspace.created_at))
        ).first()
        if workspace is None:
            report.block(
                "this project has no ontology workspace, and the agent's rule authoring "
                "records against one. Open the Ontology Studio for this project once, "
                "which creates it, then re-run"
            )
            session.commit()
            _summarize(session, project, report)
            return
        control = OntologyWorkspaceControlTool(
            session_factory=lambda: _SameSession(session),
            project_id=project.id,
            auth_user=actor,
            user_id=actor_id,
            fallback_workspace_id=str(workspace.id),
        )
        info_rule = ensure_rule(
            control,
            session=session,
            project=project,
            name="Seed: info firing",
            entity_type=entity_type.name,
            operation_type_id=auto.id,
        )
        warning_rule = ensure_rule(
            control,
            session=session,
            project=project,
            name="Seed: escalates to warning",
            entity_type=entity_type.name,
            operation_type_id=blocked.id,
        )
        critical_rule = ensure_rule(
            control,
            session=session,
            project=project,
            name="Seed: escalates to critical",
            entity_type=entity_type.name,
            operation_type_id=breaking.id,
        )
        session.flush()

        _fire_all(
            session,
            report=report,
            actor_id=actor_id,
            placed=placed,
            unplaced=unplaced,
            info_rule=info_rule,
            warning_rule=warning_rule,
            critical_rule=critical_rule,
        )
        _seed_geofence(session, project=project, report=report, actor_id=actor_id)
        session.commit()
        _summarize(session, project, report)


def _emit_live_state(
    session: Session,
    *,
    project: Project,
    entity_type: EntityTypeDefinition,
    actor_id: uuid.UUID,
    report: SeedReport,
) -> None:
    """Create one fresh, visible event for testing an already-open map."""

    from backend.modules.ontology.operations.object_state import (
        ensure_object_state,
        record_state_transition,
        state_pills_from_config,
    )

    placed = _existing(session, project, entity_type.name, PLACED_VEHICLE)
    if placed is None:
        raise SystemExit(
            "the placed seed target does not exist; run this script once without "
            "--emit-live-state first"
        )
    object_state = ensure_object_state(
        session,
        placed,
        actor_kind="system",
        actor_id=actor_id,
    )
    states = [str(row["name"]) for row in state_pills_from_config(entity_type.operational_config)]
    choices = [state for state in states if state != object_state.state]
    if not choices:
        raise SystemExit(
            f"entity type {entity_type.name!r} needs at least two declared states "
            "to emit a visible live transition"
        )
    to_state = choices[0]
    from_state = object_state.state
    record_state_transition(
        session,
        object_state=object_state,
        entity=placed,
        to_state=to_state,
        actor_kind="system",
        actor_id=actor_id,
    )
    report.note(
        f"live state event {from_state!r} -> {to_state!r} on {placed.canonical_name!r} "
        f"at {datetime.now(timezone.utc).isoformat()}"
    )


def _emit_live_incident(
    session: Session,
    *,
    project: Project,
    entity_type: EntityTypeDefinition,
    actor_id: uuid.UUID,
    report: SeedReport,
) -> None:
    """Create one fresh firing for testing an already-open incident lane."""

    placed = _existing(session, project, entity_type.name, PLACED_VEHICLE)
    rule = session.exec(
        select(OperationalRule)
        .where(col(OperationalRule.project_id) == project.id)
        .where(col(OperationalRule.name) == "Seed: info firing")
        .where(col(OperationalRule.archived_at).is_(None))
    ).first()
    if placed is None or rule is None:
        raise SystemExit(
            "the placed seed target and info rule must exist; run this script once "
            "without --emit-live-incident first"
        )
    occurrence = f"seed-live-{datetime.now(timezone.utc).isoformat()}"
    firing = fire(
        session,
        rule=rule,
        entity=placed,
        actor_id=actor_id,
        occurrence_key=occurrence,
    )
    if firing is None:
        raise SystemExit("the generated live occurrence was unexpectedly already claimed")
    report.note(
        f"live incident {firing.id} on {placed.canonical_name!r} at "
        f"{datetime.now(timezone.utc).isoformat()}"
    )


class _SameSession:
    """Hands the agent tool the session this script already holds.

    The tool opens ``self._session_factory()`` as a context manager and would
    otherwise close a session the rest of this run is still using.
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    def __enter__(self) -> Session:
        return self._session

    def __exit__(self, *_: object) -> Literal[False]:
        return False


def _fire_all(
    session: Session,
    *,
    report: SeedReport,
    actor_id: uuid.UUID,
    placed: Entity,
    unplaced: Entity,
    info_rule: OperationalRule,
    warning_rule: OperationalRule,
    critical_rule: OperationalRule,
) -> None:
    """Produce one firing per severity, plus one on an entity with no position."""

    from backend.modules.ontology.operations.run_lifecycle import execute_operation_run
    from backend.modules.ontology.rules.severity import effective_severity

    plans = [
        (info_rule, placed, "seed-info-1", True),
        (warning_rule, placed, "seed-warning-1", False),
        (critical_rule, placed, "seed-critical-1", True),
        (info_rule, unplaced, "seed-offmap-1", True),
    ]
    for rule, entity, key, execute in plans:
        firing = fire(
            session,
            rule=rule,
            entity=entity,
            actor_id=actor_id,
            occurrence_key=key,
        )
        if firing is None:
            report.note(f"{rule.name!r} on {entity.canonical_name!r}: already claimed, unchanged")
            continue
        run = (
            session.get(OntologyOperationRun, firing.operation_run_id)
            if firing.operation_run_id
            else None
        )
        if execute and run is not None and run.status == "approved":
            # Through the real executor, so a failure is a failure the product
            # produced. The broken-webhook type lands in ``failed`` here.
            try:
                execute_operation_run(
                    session,
                    run=run,
                    actor_id=actor_id,
                    caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
                )
            except Exception as exc:  # noqa: BLE001 - the failure IS the seed
                report.note(f"  execution raised, which is the seeded case: {type(exc).__name__}")
            session.flush()
        severity = effective_severity(
            declared=rule.severity,
            firing_status=firing.status,
            run_status=run.status if run is not None else None,
        )
        report.note(
            f"{rule.name!r} on {entity.canonical_name!r}: firing={firing.status} "
            f"run={run.status if run else 'none'} -> effective {severity}"
        )


def _seed_geofence(
    session: Session, *, project: Project, report: SeedReport, actor_id: uuid.UUID
) -> None:
    """A fence with a real ring, and whoever is inside it, through the sweep."""

    from backend.modules.ontology.geo.geofences import GEOFENCE_ENTITY_TYPE, create_geofence
    from backend.modules.ontology.geo.occupancy import sweep_geofence_occupancies
    from backend.modules.ontology.geo.polygon import decode_request_polygon

    name = "Seed Zone (Golden)"
    found = _existing(session, project, GEOFENCE_ENTITY_TYPE, name)
    if found is None:
        polygon = decode_request_polygon(
            {"type": "Polygon", "coordinates": [[list(point) for point in FENCE_RING]]}
        )
        found = create_geofence(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            name=name,
            polygon=polygon,
            # One of the four the product defines. "exclusion" is the one whose
            # meaning matches a truck being somewhere it should not be, which
            # is the state worth looking at on a map.
            zone_kind="exclusion",
            notes="Seeded so the ring and its occupancy can be looked at.",
            actor_id=actor_id,
        )
        report.note(f"geofence {name!r} created")
    else:
        report.note(f"geofence {name!r} already present")
    session.flush()

    # THROUGH THE SWEEP, never an INSERT: entered_at is set by the
    # reconciliation that diffs containment against the open rows, and a hand
    # written occupancy would carry a timestamp nothing computed.
    sweep = sweep_geofence_occupancies(session, project_id=project.id, tenant_id=project.tenant_id)
    report.note(
        f"sweep: {sweep.geofences} fence(s), {len(sweep.entered)} entered, "
        f"{len(sweep.exited)} exited"
    )
    if not sweep.entered and not _open_occupancies(session, project):
        report.block(
            "the sweep found nobody inside the fence. The likeliest cause is that the "
            "alert target's type has no geo_binding, so it has no placement row and "
            "containment has nothing to test -- bind latitude/longitude on that type"
        )


def _open_occupancies(session: Session, project: Project) -> list[GeofenceOccupancy]:
    return list(
        session.exec(
            select(GeofenceOccupancy)
            .where(col(GeofenceOccupancy.project_id) == project.id)
            .where(col(GeofenceOccupancy.exited_at).is_(None))
        )
    )


def _summarize(session: Session, project: Project, report: SeedReport) -> None:
    firings = list(
        session.exec(
            select(OperationalRuleFiring).where(col(OperationalRuleFiring.project_id) == project.id)
        )
    )
    occupancies = _open_occupancies(session, project)
    print("\nState now:")
    print(f"  firings: {len(firings)}")
    print(f"  open occupancies: {len(occupancies)}")
    if report.blocked:
        print("\nBlocked, and these are findings rather than script bugs:")
        for message in report.blocked:
            print(f"  - {message}")


if __name__ == "__main__":
    main()
