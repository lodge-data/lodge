"""Provider records built from an action's inputs.

A ``connector_write`` action may declare ``record_template``: the provider
record's fields, where ``{{input}}`` names one of the action's inputs. A field
that is exactly one placeholder takes that input's value as is (a list stays a
list); a placeholder inside longer text is replaced by the value's text. A
field whose only placeholder has no value is left out, so optional provider
fields stay unset rather than sent empty.

This is how an operational rule fills a provider record from the object it
fired on: the rule binds action inputs to object properties, and the template
places them in the record.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from backend.core.connectors.writers import WriteRecordType
from backend.modules.ontology.operations.errors import OperationValidationError

_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
_OMIT = object()


def template_inputs(template: Any) -> set[str]:
    """Every action input a template refers to."""
    if isinstance(template, str):
        return set(_PLACEHOLDER.findall(template))
    if isinstance(template, list):
        return set().union(*(template_inputs(item) for item in template))
    if isinstance(template, dict):
        return set().union(*(template_inputs(value) for value in template.values()))
    return set()


def validate_template(
    template: Any, input_names: set[str], kind: WriteRecordType, operation: str
) -> None:
    """The template fills only fields this write accepts, and every field it needs."""
    if not isinstance(template, dict) or not template:
        raise OperationValidationError("record_template must name at least one record field.")
    if kind.fields:
        applicable = {field.name for field in kind.fields if field.applies_to(operation)}
        extra = set(template) - applicable
        if extra:
            raise OperationValidationError(
                f"A {kind.label or kind.name} {operation} has no {', '.join(sorted(extra))} field."
            )
        missing = [
            field.name
            for field in kind.fields
            if operation in field.required_for and template.get(field.name) in (None, "", [], {})
        ]
        if missing:
            raise OperationValidationError(
                f"Fill in {', '.join(missing)} for this {kind.label or kind.name} {operation}."
            )
    unknown = template_inputs(template) - input_names
    if unknown:
        raise OperationValidationError(
            f"The record uses {', '.join(sorted(unknown))}, which "
            f"{'is not an action input' if len(unknown) == 1 else 'are not action inputs'}."
        )


Escape = Callable[[str], str]


def _render(value: Any, inputs: dict[str, Any], escape: Escape) -> Any:
    if isinstance(value, str):
        whole = _PLACEHOLDER.fullmatch(value.strip())
        if whole:
            found = inputs.get(whole.group(1))
            if found in (None, ""):
                return _OMIT
            return escape(found) if isinstance(found, str) else found
        return _PLACEHOLDER.sub(
            lambda match: (
                "" if inputs.get(match.group(1)) is None else escape(str(inputs[match.group(1)]))
            ),
            value,
        )
    if isinstance(value, list):
        rendered = (_render(item, inputs, escape) for item in value)
        return [item for item in rendered if item is not _OMIT]
    if isinstance(value, dict):
        fields = {key: _render(item, inputs, escape) for key, item in value.items()}
        return {key: item for key, item in fields.items() if item is not _OMIT}
    return value


def build_record(
    config: dict[str, Any], parameters: dict[str, Any], escape: Escape | None = None
) -> dict[str, Any]:
    """The provider record for one run: the template filled in, then the ``record`` input.

    ``escape`` is the writer's ``escape_input``: every text value an input
    supplies is escaped so object data cannot act as provider markup. A
    non-text input (a list, a number) is placed as is and validated by the
    writer.
    """
    record: dict[str, Any] = {}
    template = config.get("record_template")
    if template:
        record.update(_render(template, parameters, escape or (lambda text: text)))
    supplied = parameters.get("record")
    if supplied is not None:
        if not isinstance(supplied, dict):
            raise OperationValidationError("The record input must be an object.")
        record.update(supplied)
    if not record:
        raise OperationValidationError("This action requires a record object input.")
    return record
