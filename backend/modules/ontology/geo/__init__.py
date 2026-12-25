"""Geographic placement: turning declared bindings into resolved coordinates.

``bindings`` reads the declaration off the entity type, ``placement`` resolves
one entity's properties against it, and ``writer`` is the single place that
creates, updates or removes an ``entity_geo_positions`` row.

Import from those modules directly, with one exception: the names an API layer
needs are re-exported here. An API module has no business reaching into a writer
internals module, and these three are the package's contract with its callers
rather than any one module's -- the two errors it must turn into 4xx, and the
one call that drives a deferred placement pass for a type definition.
"""

from backend.modules.ontology.geo.writer import (
    GeoBindingNotDeclaredError,
    GeoPlacementTooLargeError,
    place_type_definition_page,
)

__all__ = [
    "GeoBindingNotDeclaredError",
    "GeoPlacementTooLargeError",
    "place_type_definition_page",
]
