"""Save immutable benchmark versions and attest to the authority approving them."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.aggregate_rules import AggregateReleaseDefinition
from backend.modules.permissions.data_access.authority import Action, Actor, Need, require
from backend.modules.permissions.data_access.dimension_names import (
    dimension_in_project,
    key_in_project,
)
from backend.modules.permissions.data_access.rule_store import RuleConflict, RuleError, RuleNotFound


def _authorize(session: Session, project: uuid.UUID, actor: Actor, rule_id: uuid.UUID) -> None:
    from backend.modules.permissions.data_access.configuration_writes import (
        authorize_configuration_write,
    )

    authorize_configuration_write(
        session, project, actor.user_id, operation="aggregates", targets=[str(rule_id)]
    )
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))"),
        {"p": project},
    )


def disclosure_policy(session: Session, project_id: uuid.UUID) -> uuid.UUID:
    return session.execute(
        text("SELECT id FROM access_aggregate_disclosure_policies WHERE project_id=:p"),
        {"p": project_id},
    ).scalar_one()


def get_benchmark(session: Session, project_id: uuid.UUID, rule_id: uuid.UUID) -> dict[str, Any]:
    row = (
        session.execute(
            text(
                "SELECT r.id,r.name,r.enabled,r.current_version,v.definition,"
                "v.approved_by,v.approved_at,v.revoked_at "
                "FROM access_aggregate_rules r JOIN access_aggregate_rule_versions v "
                "ON v.rule_id=r.id AND v.version=r.current_version WHERE r.id=:id AND "
                "r.project_id=:p"
            ),
            {"id": rule_id, "p": project_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise RuleNotFound("Benchmark rule not found")
    return dict(row)


def list_benchmarks(session: Session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in session.execute(
            text(
                "SELECT r.id,r.name,r.enabled,r.current_version,v.definition,"
                "v.approved_by,v.approved_at,v.revoked_at "
                "FROM access_aggregate_rules r JOIN access_aggregate_rule_versions v "
                "ON v.rule_id=r.id AND v.version=r.current_version WHERE "
                "r.project_id=:p ORDER BY r.name"
            ),
            {"p": project_id},
        ).mappings()
    ]


def _validate(session: Session, project: uuid.UUID, definition: AggregateReleaseDefinition) -> None:
    if definition.privacy.disclosurepolicy != disclosure_policy(session, project):
        raise RuleError("Benchmarks must use this project's shared disclosure policy")
    for source in definition.sources:
        from backend.modules.permissions.data_access.record_source import table_of

        if source.kind.value in {"model_studio", "ontology_studio"}:
            raise RuleError("Choose a table or record source inside the model workspace")
        if source.kind.value == "relationship":
            from backend.core.ontology.relationship_access_sql import (
                network_relationship_access_sql,
            )

            found = session.scalar(
                text("SELECT id FROM (" + network_relationship_access_sql() + ") r"),
                {
                    "project_id": project,
                    "relationship_ids": [source.id],
                    "tenant_id": session.scalar(
                        text("SELECT tenant_id FROM projects WHERE id=:p"), {"p": project}
                    ),
                    "current_project_branch_id": None,
                },
            )
        else:
            found = session.execute(
                text(f"SELECT id FROM {table_of(source.kind)} WHERE id=:id AND project_id=:p"),
                {"id": source.id, "p": project},
            ).scalar()
        if found is None:
            raise RuleError("A benchmark source is unavailable in this project")
    audience = definition.resultaudience
    dimensions = {
        row.id: row.kind
        for row in session.execute(
            text(f"SELECT id,kind FROM access_dimensions WHERE {dimension_in_project('id', ':p')}"),
            {"p": project},
        )
    }
    keys = {
        row.id: (row.dimension_id, row.kind)
        for row in session.execute(
            text(
                "SELECT k.id,k.dimension_id,d.kind FROM access_keys k JOIN access_dimensions d "
                f"ON d.id=k.dimension_id WHERE {key_in_project('k.id', ':p')}"
            ),
            {"p": project},
        )
    }
    for scope in audience.scopes:
        if dimensions.get(scope.dimension_id) != "scope" or any(
            keys.get(key) != (scope.dimension_id, "scope") for key in scope.acceptable_keys
        ):
            raise RuleError("A result audience key is outside this project's scope dimension")
    if any(keys.get(key, (None, None))[1] != "marking" for key in audience.markings):
        raise RuleError("A result audience clearance is outside this project")


def save_benchmark(
    session: Session,
    project: uuid.UUID,
    actor: Actor,
    *,
    name: str,
    definition: AggregateReleaseDefinition,
    rule_id: uuid.UUID | None = None,
    expected_version: int | None = None,
) -> dict[str, Any]:
    name = name.strip()
    if not name:
        raise RuleError("A benchmark rule needs a name")
    _validate(session, project, definition)
    identifier = rule_id or uuid.uuid4()
    _authorize(session, project, actor, identifier)
    if rule_id is None:
        version = 1
        session.execute(
            text(
                "INSERT INTO access_aggregate_rules(id,tenant_id,project_id,name,created_by) "
                "SELECT :id,tenant_id,id,:name,:actor FROM projects WHERE id=:p"
            ),
            {"id": identifier, "p": project, "name": name, "actor": actor.user_id},
        )
    else:
        session.execute(
            text("SELECT id FROM access_aggregate_rules WHERE id=:id AND project_id=:p FOR UPDATE"),
            {"id": identifier, "p": project},
        )
        current = get_benchmark(session, project, identifier)
        if current["current_version"] != expected_version:
            raise RuleConflict("This benchmark changed. Reload before saving.")
        version = current["current_version"] + 1
        session.execute(
            text(
                "UPDATE access_aggregate_rules SET "
                "current_version=:version,name=:name,updated_at=now() WHERE id=:id"
            ),
            {"id": identifier, "version": version, "name": name},
        )
    session.execute(
        text(
            "INSERT INTO access_aggregate_rule_versions(tenant_id,"
            "project_id,rule_id,version,definition,created_by) "
            "SELECT tenant_id,id,:rule,:version,CAST(:definition AS jsonb),:actor "
            "FROM projects WHERE id=:p"
        ),
        {
            "p": project,
            "rule": identifier,
            "version": version,
            "definition": definition.model_dump_json(),
            "actor": actor.user_id,
        },
    )
    return get_benchmark(session, project, identifier)


def _audience_needs(
    session: Session, project: uuid.UUID, definition: AggregateReleaseDefinition
) -> set[Need]:
    needs = {
        Need(action, scope.dimension_id, key)
        for scope in definition.resultaudience.scopes
        for key in scope.acceptable_keys
        for action in (Action.ASSIGN, Action.GRANT)
    }
    for key, dimension in session.execute(
        text(
            f"SELECT id,dimension_id FROM access_keys WHERE {key_in_project('id', ':p')} "
            "AND id=ANY(:keys)"
        ),
        {"p": project, "keys": list(definition.resultaudience.markings)},
    ):
        needs.update(Need(action, dimension, key) for action in (Action.ASSIGN, Action.GRANT))
    return needs


def request_benchmark_approval(
    session: Session, project: uuid.UUID, actor: Actor, rule_id: uuid.UUID, expected_version: int
) -> Any:
    """Persist approval work; only the worker may attest to the complete cohort."""
    _authorize(session, project, actor, rule_id)
    current = get_benchmark(session, project, rule_id)
    if current["current_version"] != expected_version:
        raise RuleConflict("This benchmark changed. Review its current version before approving.")
    if current["revoked_at"] is not None or current["approved_at"] is not None:
        raise RuleError("Save a new version before requesting another approval")
    definition = AggregateReleaseDefinition.model_validate(current["definition"])
    _validate(session, project, definition)
    require(session, project, actor, _audience_needs(session, project, definition))
    from backend.modules.permissions.data_access.aggregate_jobs import enqueue_approval

    return enqueue_approval(session, project, rule_id, expected_version, actor.user_id)


def revoke_benchmark(
    session: Session, project: uuid.UUID, actor: Actor, rule_id: uuid.UUID, expected_version: int
) -> None:
    _authorize(session, project, actor, rule_id)
    current = get_benchmark(session, project, rule_id)
    if current["current_version"] != expected_version:
        raise RuleConflict("This benchmark changed. Reload before revoking.")
    session.execute(
        text(
            "UPDATE access_aggregate_rule_versions SET revoked_at=now() "
            "WHERE rule_id=:id AND version=:version AND revoked_at IS NULL"
        ),
        {"id": rule_id, "version": expected_version},
    )
