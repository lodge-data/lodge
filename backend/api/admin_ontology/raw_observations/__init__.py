"""Admin triage API for raw ontology observations (unbound types).

See ``base.py`` for the module-level design note. Route handlers are split
across sibling modules by concern (groups, properties, rebind sweep, type
proposals, curation counts); importing them here attaches every route to the
shared ``router`` via decorators at import time, matching how this package
was a single flat module before the split.
"""

from __future__ import annotations

from backend.api.admin_ontology.raw_observations.base import router
from backend.api.admin_ontology.raw_observations.models import (
    CurationCounts,
    RawObservationGroup,
    RawObservationGroupList,
    RawObservationGroupUpdate,
)
from backend.api.admin_ontology.raw_observations.queries import UNBOUND_TYPE_KINDS
from backend.api.admin_ontology.raw_observations.routes_counts import (
    get_curation_counts,
)
from backend.api.admin_ontology.raw_observations.routes_groups import (
    bind_raw_observation_group,
    dismiss_raw_observation_group,
    list_raw_observation_groups,
)
from backend.api.admin_ontology.raw_observations.routes_properties import (
    bind_property_group,
)
from backend.api.admin_ontology.raw_observations.routes_proposals import (
    approve_type_proposal,
    list_type_proposals,
)
from backend.api.admin_ontology.raw_observations.routes_rebind import (
    rebind_sweep_endpoint,
)

__all__ = [
    "CurationCounts",
    "RawObservationGroup",
    "RawObservationGroupList",
    "RawObservationGroupUpdate",
    "UNBOUND_TYPE_KINDS",
    "router",
    "bind_property_group",
    "bind_raw_observation_group",
    "dismiss_raw_observation_group",
    "get_curation_counts",
    "list_raw_observation_groups",
    "list_type_proposals",
    "approve_type_proposal",
    "rebind_sweep_endpoint",
]
