"""Recording what an operation's agent task actually read.

An ``agent_task`` action asks a model a question about one object. Until this
existed, the answer had nowhere governed to land: the agent's text went to
``run.result`` and the operation's ``effect_schema`` renders exclusively from
``run.parameters``, so nothing the agent read could reach the target's
properties. The workaround was to hand the agent the governed-operation tools
and let it write through a second path, which put the operation's real writes
outside the schema that is supposed to declare them.

The reported values are merged onto the run's parameters instead, so the agent's
answer is validated by the same ``parameter_schema`` an operator's input is,
and applied by the same ``effect_schema``. One declared write path, whoever
supplied the values.
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations.effects_related_entities import (
    validate_reported_related_items,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.run_validation import merge_operation_parameters

#: Where a run records which parameters its agent actually reported.
REPORTED_PARAMETERS_KEY = "reported_parameters"


def record_agent_operation_result(
    session: Session,
    *,
    run: OntologyOperationRun,
    operation_type: OntologyOperationTypeDefinition,
    values: dict[str, Any],
) -> list[str]:
    """Merge an agent's reported values onto an executing run's parameters.

    Returns the parameter names whose value actually changed. Validation is the
    operation type's own ``parameter_schema``, applied to the MERGED mapping
    rather than to the incoming fragment: a report that satisfies the schema
    only in isolation, but contradicts a parameter an operator already set,
    has to be refused before the effects read it.
    """

    if not isinstance(values, dict):
        raise OperationValidationError("reported values must be an object")
    if not values:
        # Accepting an empty report ended the agent's turn with nothing to
        # apply: the run then failed as if the agent had never reported. Hand
        # it back so the agent does the work and reports what it found.
        declared = ((operation_type.parameter_schema or {}).get("properties") or {}).keys()
        raise OperationValidationError(
            "An empty report records nothing. Establish the values first, then report "
            "them in one call" + (f": {', '.join(sorted(declared))}." if declared else ".")
        )
    if run.status != "executing":
        # Reported by a worker for the run it is executing. Any other status
        # means the run finished, was cancelled, or has not started, and
        # accepting values then would edit an operation nobody is watching.
        raise OperationValidationError(
            f"operation run is {run.status}, so its result can no longer be reported"
        )

    merged, changed = merge_operation_parameters(
        operation_type,
        dict(run.parameters or {}),
        values,
        readonly_error=(
            "{name!r} is not a parameter this operation accepts from its agent. "
            "Report only the fields in the schema you were given."
        ),
    )
    validate_reported_related_items(operation_type, values)
    run.parameters = merged
    # Recorded on the run, not inferred later from whether the parameters look
    # populated. An effect renders every key it declares, and an unreported
    # parameter renders as None, so "the agent reported" and "the parameters
    # happen to be non-empty" must not be the same question: an operator's
    # dispatch values would answer the second one yes while the agent had said
    # nothing, and the effects would write None over the rest.
    result = dict(run.result or {})
    already = result.get(REPORTED_PARAMETERS_KEY)
    result[REPORTED_PARAMETERS_KEY] = sorted(
        set(already if isinstance(already, list) else []) | {str(name) for name in values}
    )
    run.result = result
    session.add(run)
    # Citations the agent reported are checked against the documents they
    # name, so the reviewer sees which ones hold before the run is accepted.
    from backend.modules.document_citations.run_citations import (
        record_run_citation_verification,
    )

    record_run_citation_verification(session, run, actor=run.executed_by or run.proposed_by)
    return changed


__all__ = ["REPORTED_PARAMETERS_KEY", "record_agent_operation_result"]
