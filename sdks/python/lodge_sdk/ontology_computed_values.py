"""Computed-value reads mixed into :class:`OntologyReads`.

A property value written by an operation run or a pipeline's property
writeback step names the run that produced it and the inputs it read. This
read reports, per computed property, whether any of those inputs has changed
since, which inputs changed, and how to produce the value again.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from lodge_sdk.ontology_validation import _text

if TYPE_CHECKING:
    from lodge_sdk.client import LodgeClient


class OntologyComputedValueReadsMixin:
    """Computed-value staleness for :class:`lodge_sdk.ontology.OntologyReads`."""

    if TYPE_CHECKING:
        _client: LodgeClient

        def _params(self, **query: Any) -> dict[str, Any]: ...

        def _entity_path(self, entity_id: str, suffix: str = "") -> str: ...

    def get_entity_computed_values(
        self, entity_id: str, *, property_name: Optional[str] = None
    ) -> Any:
        """Every computed property of the entity, with ``stale`` and ``changed_inputs``.

        Each value's ``rerun`` says how to produce it again: an
        ``operation_run`` (create a run of ``operation_type_id`` on
        ``target_entity_id`` with ``parameters``) or a ``pipeline_run`` (start
        a run of ``definition_id``). ``parameters`` is present only when the
        caller may read operation runs. Re-running clears ``stale``. An input
        that is gone or not readable has ``change`` ``unavailable`` and a null
        ``entity_id``.
        """

        return self._client.get(
            self._entity_path(entity_id, "/computed-values"),
            params=self._params(
                property_name=(
                    None if property_name is None else _text(property_name, "property_name")
                )
            ),
        )
