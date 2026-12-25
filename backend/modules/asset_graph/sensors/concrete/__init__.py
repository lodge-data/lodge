"""Concrete @sensor registrations for Lodge pipelines.

Importing this package triggers every submodule's @sensor decorator,
so the sensor registry is populated. The app + worker startup paths
import this module so the dispatcher sees real sensors.

Concrete sensors bridge domain events to partition-aware asset
dispatch requests.
"""

from backend.modules.asset_graph.sensors.concrete import (
    entities,  # noqa: F401
    network_graph_projection,  # noqa: F401
    network_mapping,  # noqa: F401
    tabular_ontology,  # noqa: F401
)

__all__: list[str] = []
