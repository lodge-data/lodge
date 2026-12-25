"""Source-identifier resolution mixed into :class:`OntologyReads`.

A record from another system names an entity by that system's key. One
request answers which Lodge entities those keys belong to, following merges.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional, Sequence

from lodge_sdk.ontology_validation import OntologyRequestError, _text

if TYPE_CHECKING:
    from lodge_sdk.client import LodgeClient


class OntologyIdentifierReadsMixin:
    """Identifier resolution for :class:`lodge_sdk.ontology.OntologyReads`."""

    if TYPE_CHECKING:
        _client: LodgeClient

        def _params(self, **query: Any) -> dict[str, Any]: ...

    def resolve_identifiers(
        self,
        namespace: str,
        values: Sequence[str | int],
        *,
        entity_type: Optional[str] = None,
    ) -> dict[str, Any]:
        """Find the entities that answer to source identifiers, following merges.

        A record that still names a merged-away entity by its old id resolves to
        the entity that survived. Every value comes back in ``items``, in order:
        ``status`` is ``resolved``, ``ambiguous`` (several entities answer; all
        are in ``matches``) or ``unresolved``.
        """

        name = _text(namespace, "namespace")
        if not name:
            raise OntologyRequestError("namespace is required.")
        if isinstance(values, (str, bytes)) or not values:
            raise OntologyRequestError("values must contain at least one identifier.")
        submitted: list[str] = []
        for value in values:
            if isinstance(value, bool) or not isinstance(value, (str, int)) or value == "":
                raise OntologyRequestError(
                    "Each identifier value must be a non-empty string or an integer."
                )
            submitted.append(str(value))
        return self._client.post(
            "/api/ontology/identifiers/resolve",
            params=self._params(),
            read=True,
            json_body={
                "namespace": name,
                "values": submitted,
                "entity_type": _text(entity_type, "entity_type"),
            },
        )
