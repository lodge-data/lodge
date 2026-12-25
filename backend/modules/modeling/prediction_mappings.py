"""Give each new prediction table the ontology mapping its predictions need.

A model scores one input at a time, and each (model version, input, branch)
gets its own prediction table. A table without an active mapping projects
nothing, so a pipeline that scores every newly uploaded video would land
predictions no one can see as entities. A ``model_predict`` step names an
existing mapping as its template; when a run produces a table with no active
mapping, the template's contract is approved onto it.

The approved mapping records the template and the input it predicts. When an
earlier prediction of that input by the same model has an active mapping with the
same identity contract, from this template or an earlier one, the new mapping declares it
replaces that one, so a model upgrade refreshes the same entities instead of
minting a parallel set (see ``tabular_mapping.replacement``).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.modeling.lifecycle import ModelRun
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.modeling.finalization import prediction_input_identity
from backend.modules.ontology.tabular_mapping.replacement import (
    REPLACES_MAPPING_ID_KEY,
    active_mappings_where,
    replacement_mismatch,
    visible_mapping,
)

#: Records which template a mapping was approved from.
TEMPLATE_MAPPING_ID_KEY = "template_mapping_id"
#: Records the prediction input (``video:<id>`` or ``datatable:<id>``) the table holds.
PREDICTION_INPUT_KEY = "prediction_input"
#: Keys that describe a mapping's own table and history, never copied.
_PER_TABLE_KEYS = frozenset(
    {"schema_fingerprint", REPLACES_MAPPING_ID_KEY, TEMPLATE_MAPPING_ID_KEY, PREDICTION_INPUT_KEY}
)


class PredictionMappingError(ValueError):
    """The template cannot be applied to the prediction table."""


def template_mapping(
    session: Session, template_id: uuid.UUID, *, project_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> TabularOntologyMapping:
    template = visible_mapping(session, template_id, tenant_id=tenant_id)
    if template is None or template.project_id != project_id:
        raise PredictionMappingError("output_mapping_template_id is not a mapping in this project")
    if template.status == "purged":
        raise PredictionMappingError("output_mapping_template_id names a purged mapping")
    return template


def checked_template_id(
    session: Session, raw: object, *, project_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> uuid.UUID | None:
    """The configured template id after checking it names a usable mapping, or None."""
    if raw in (None, ""):
        return None
    try:
        template_id = uuid.UUID(str(raw))
    except ValueError as exc:
        raise PredictionMappingError("output_mapping_template_id must be a UUID") from exc
    template_mapping(session, template_id, project_id=project_id, tenant_id=tenant_id)
    return template_id


def ensure_prediction_mapping(
    session: Session, *, run: ModelRun, template_id: uuid.UUID
) -> TabularOntologyMapping:
    """The active mapping on ``run``'s prediction table, approved from the template if absent."""

    from backend.modules.ontology.tabular_mapping.common import MappingValidationError
    from backend.modules.ontology.tabular_mapping.service import create_manual_tabular_mapping

    if run.output_datatable_id is None:
        raise PredictionMappingError("the model run produced no prediction table")
    table = session.get(DataTable, run.output_datatable_id)
    if table is None:
        raise PredictionMappingError("the prediction table no longer exists")
    template = template_mapping(
        session, template_id, project_id=run.project_id, tenant_id=run.tenant_id
    )
    existing = _active_counterpart(session, table.id, template)
    if existing is not None:
        return existing

    config: dict[str, Any] = {
        key: value
        for key, value in (template.mapping_config or {}).items()
        if key not in _PER_TABLE_KEYS
    }
    config[TEMPLATE_MAPPING_ID_KEY] = str(template.id)
    prediction_input = _prediction_input(run)
    if prediction_input is not None:
        config[PREDICTION_INPUT_KEY] = prediction_input
        predecessor = _previous_mapping(session, template, run, prediction_input)
        if predecessor is not None:
            config[REPLACES_MAPPING_ID_KEY] = str(predecessor.id)
    try:
        return create_manual_tabular_mapping(
            session,
            datatable=table,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            actor_id=run.requested_by,
            mapping_config=config,
            title=f"{table.display_name} (from template {template.id})",
            proposed_by="pipeline",
        )
    except MappingValidationError as exc:
        raise PredictionMappingError(
            f"the template mapping does not fit the prediction table: {exc}"
        ) from exc


def _compatible_active(
    session: Session, template: TabularOntologyMapping, criteria: list[Any]
) -> list[TabularOntologyMapping]:
    """Active mappings matching ``criteria`` that share the template's identity contract."""
    return [
        mapping
        for mapping in active_mappings_where(
            session, project_id=template.project_id, tenant_id=template.tenant_id, criteria=criteria
        )
        if replacement_mismatch(mapping.mapping_config, template.mapping_config) is None
    ]


def _active_counterpart(
    session: Session, datatable_id: uuid.UUID, template: TabularOntologyMapping
) -> TabularOntologyMapping | None:
    """The table's active mapping with the template's identity contract, if any."""
    found = _compatible_active(
        session, template, [col(TabularOntologyMapping.datatable_id) == datatable_id]
    )
    return found[0] if found else None


def _previous_mapping(
    session: Session, template: TabularOntologyMapping, run: ModelRun, prediction_input: str
) -> TabularOntologyMapping | None:
    """The newest active mapping of an earlier prediction of the same input by the same model.

    Any template qualifies: a model upgrade that adds output columns needs a new template (the
    old one's table lacks them), and must still refresh the same entities. A mapping approved
    before inputs were recorded is identified by its table's own model run.
    """
    candidates = _compatible_active(
        session, template, [col(TabularOntologyMapping.datatable_id) != run.output_datatable_id]
    )
    runs = _latest_runs(session, run.project_id, [mapping.datatable_id for mapping in candidates])
    matches = [
        mapping
        for mapping in candidates
        if (source := runs.get(mapping.datatable_id)) is not None
        and source.model_id == run.model_id
        and (mapping.mapping_config.get(PREDICTION_INPUT_KEY) or _prediction_input(source))
        == prediction_input
    ]
    return max(matches, key=lambda mapping: mapping.created_at, default=None)


def _prediction_input(run: ModelRun) -> str | None:
    bindings = [item for item in run.input_bindings or [] if item.get("role") == "prediction"]
    if len(bindings) != 1:
        return None
    kind, input_id = prediction_input_identity(bindings[0])
    return f"{kind}:{input_id}"


def _latest_runs(
    session: Session, project_id: uuid.UUID, datatable_ids: list[uuid.UUID]
) -> dict[uuid.UUID, ModelRun]:
    """The newest succeeded model run of the project that wrote each table, in one query."""
    if not datatable_ids:
        return {}
    latest: dict[uuid.UUID, ModelRun] = {}
    for run in session.exec(
        select(ModelRun)
        .where(col(ModelRun.project_id) == project_id)
        .where(col(ModelRun.output_datatable_id).in_(datatable_ids))
        .where(col(ModelRun.status) == "succeeded")
        .order_by(col(ModelRun.created_at).desc())
    ).all():
        if run.output_datatable_id is not None:
            latest.setdefault(run.output_datatable_id, run)
    return latest


__all__ = [
    "PREDICTION_INPUT_KEY",
    "PredictionMappingError",
    "TEMPLATE_MAPPING_ID_KEY",
    "checked_template_id",
    "ensure_prediction_mapping",
    "template_mapping",
]
