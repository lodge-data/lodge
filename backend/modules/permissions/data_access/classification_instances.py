"""Keep each physical instance's rule effects before projecting logical access."""

import uuid
from collections.abc import Sequence
from typing import NamedTuple

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.evaluation import ClassificationResult
from backend.modules.permissions.data_access.rules import AccessOperation
from backend.modules.permissions.data_access.store import intern_requirements


class ReplacedEffects(NamedTuple):
    logical: uuid.UUID
    # False when the instance's effect rows came out exactly as they were, so the
    # logical asset's projected access already reflects them.
    changed: bool


_EFFECT_COLUMNS = "logical_asset_id,operation,property_name,tuple_id,original_property_names"


def _effect_set(rows) -> set[tuple]:
    return {
        (logical, operation, name, tuple_id, tuple(originals or ()))
        for logical, operation, name, tuple_id, originals in rows
    }


def replace_effects(
    session: Session,
    project: uuid.UUID,
    kind: AssetKind,
    instance: uuid.UUID,
    rule: uuid.UUID,
    operations: frozenset[AccessOperation],
    result: ClassificationResult,
) -> ReplacedEffects:
    logical = session.scalar(
        text("SELECT lodge_private.logical_access_target(:p,:kind,:id)"),
        {"p": project, "kind": kind.value, "id": instance},
    )
    params = {"p": project, "kind": kind.value, "id": instance, "rule": rule, "logical": logical}
    before = _effect_set(
        session.execute(
            text(
                "DELETE FROM lodge_private.classification_instance_effects WHERE project_id=:p "
                "AND rule_id=:rule AND target_kind=:kind AND instance_id=:id "
                f"RETURNING {_EFFECT_COLUMNS}"
            ),
            params,
        )
    )
    required = {"": result.record, **result.properties}
    for name, requirement in required.items():
        if requirement.is_open:
            continue
        tuple_id = intern_requirements(session, project, requirement)
        session.execute(
            text(
                "INSERT INTO lodge_private.classification_instance_effects"
                "(project_id,rule_id,target_kind,"
                "instance_id,logical_asset_id,operation,property_name,tuple_id,"
                "original_property_names) "
                "SELECT :p,:rule,:kind,:id,:logical,operation,"
                "CASE WHEN :kind='datatable' THEN pg_catalog.lower(:name) ELSE :name "
                "END,:tuple,CASE WHEN :kind='datatable' AND :name<>'' THEN "
                "ARRAY[CAST(:name AS text)] END "
                "FROM unnest(CAST(:operations AS text[])) operation "
                "ON CONFLICT(project_id,rule_id,target_kind,instance_id,operation,property_name) "
                "DO UPDATE SET tuple_id=public.lodge_combine_access_tuples(EXCLUDED.project_id,"
                "ARRAY[classification_instance_effects.tuple_id,EXCLUDED.tuple_id]),"
                "original_property_names=lodge_private.merge_column_originals(jsonb_build_array("
                "to_jsonb(classification_instance_effects.original_property_names),"
                "to_jsonb(EXCLUDED.original_property_names)))"
            ),
            {
                **params,
                "tuple": tuple_id,
                "name": name,
                "operations": ["read"] if "read" in operations else sorted(operations),
            },
        )
    after = _effect_set(
        session.execute(
            text(
                f"SELECT {_EFFECT_COLUMNS} FROM lodge_private.classification_instance_effects "
                "WHERE project_id=:p AND rule_id=:rule AND target_kind=:kind AND instance_id=:id"
            ),
            params,
        )
    )
    return ReplacedEffects(uuid.UUID(str(logical)), after != before)


def project_effects(
    session: Session, project: uuid.UUID, kind: AssetKind, logical: uuid.UUID, rule: uuid.UUID
) -> None:
    session.execute(
        text("SELECT lodge_private.project_classification_instances(:p,:kind,:logical,:rule)"),
        {"p": project, "kind": kind.value, "logical": logical, "rule": rule},
    )


def remove_instances(
    session: Session, project: uuid.UUID, kind: AssetKind, ids: Sequence[uuid.UUID]
) -> None:
    targets = session.execute(
        text(
            "DELETE FROM lodge_private.classification_instance_effects WHERE project_id=:p "
            "AND target_kind=:kind AND instance_id=ANY(:ids) RETURNING logical_asset_id,rule_id"
        ),
        {"p": project, "kind": kind.value, "ids": list(ids)},
    ).all()
    for logical, rule in sorted(set(targets)):
        project_effects(session, project, kind, logical, rule)
