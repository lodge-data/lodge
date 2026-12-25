"""Stratum- and hierarchy-aware type comparability for resolution blocking.

Entity resolution no longer partitions candidates by exact entity type. Two
entities of *different* types can be the same real-world thing ("Holy Spirit"
the parish vs "Holy Spirit Church" the organization), so the type is a signal
the adjudicator weighs, not a hard wall. This module decides which types are
*comparable* — eligible to be blocked together into candidate pairs.

Policy (driven by ``entity_type_definitions``: the ``stratum`` column and the
``parent_type`` DAG):

* Only ``world``-stratum types resolve at all. ``operational`` / ``actor`` /
  ``evidence`` types are process / system / provenance objects and are never
  resolution candidates.
* Two world types are comparable iff they are the same *rigid family*: they
  share a ``parent_type`` DAG root AND the same person-like class. Walking
  ``parent_type`` to the root, org-rooted types block with org-rooted,
  place-rooted with place-rooted, person-rooted with person-rooted. The hard
  person-like boundary (``PERSON_LIKE_ENTITY_TYPES``) is kept as an explicit
  backstop so a saint-named person is never dragged into a parish family, even
  under a mis-parented DAG.
* Pre-stratification safety: a project with no type definitions behaves exactly
  as before — a concrete type is comparable only with itself (same-type-only),
  and the ``*`` wildcard still blocks across every type. An entity type that has
  no definition row (while the project has others) is likewise treated as
  same-type-only, since its stratum is unknown.

The blocking systems consume :class:`TypeCandidateScope` (via
:func:`candidate_type_scope`), which carries everything the SQL/vector filters
need: whether the scope is the wildcard, the concrete comparable set, and the
known non-world type names to exclude under the wildcard.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlmodel import Session

from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.knowledge.entity_type_definitions import STRATUM_WORLD
from backend.modules.ontology.entity_types.service import list_type_definitions
from backend.modules.ontology.identity_resolution.person_types import (
    is_person_like_entity_type,
)
from backend.modules.ontology.identity_resolution.type_hierarchy import (
    dag_root as _dag_root,
)
from backend.modules.ontology.identity_resolution.type_hierarchy import (
    depths_from_parent_map,
    same_or_descendant_type,
)

# The wildcard scope key ("resolve across every type"), mirroring
# ``ENTITY_RESOLUTION_CONTRACT_WILDCARD``. Kept local so this module has no
# dependency on the asset-contracts package.
WILDCARD_ENTITY_TYPE = "*"


class AllWorld:
    """Sentinel: compare against every world-stratum type (the ``*`` scope)."""

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "ALL_WORLD"


ALL_WORLD = AllWorld()


@dataclass(frozen=True)
class _ProjectTypeGraph:
    """A project's entity-type stratum + parent-DAG, loaded once."""

    stratum_by_type: dict[str, str]
    parent_by_type: dict[str, str | None]


@dataclass(frozen=True)
class TypeCandidateScope:
    """Resolved comparability scope for one resolution run.

    ``all_world`` is the wildcard ``*`` scope. ``comparable`` is the concrete
    rigid family (always includes the scoped type) for a concrete scope, empty
    when the scope is the wildcard or a non-world type. ``excluded_non_world``
    is the set of known non-world type names to exclude under the wildcard.
    ``is_empty`` marks a concrete non-world scope, which must never produce
    candidates.
    """

    all_world: bool
    comparable: tuple[str, ...]
    excluded_non_world: tuple[str, ...]
    is_empty: bool

    def sql_params(self, *, param_prefix: str = "") -> dict[str, object]:
        """Bind params for :func:`type_scope_predicate` with the same ``param_prefix``."""

        return {
            f"{param_prefix}type_scope_all_world": self.all_world,
            f"{param_prefix}type_scope_comparable": list(self.comparable),
            f"{param_prefix}type_scope_excluded": list(self.excluded_non_world),
            **branch_scope_sql_params(),
        }


def type_scope_predicate(alias: str, *, param_prefix: str = "", main_only: bool = False) -> str:
    """A SQL predicate that keeps only in-scope entities of table ``alias``.

    Concrete scope: ``alias.entity_type = ANY(comparable)``. Wildcard scope:
    every type except the known non-world ones. Cast to ``text[]`` so empty
    binds keep a defined element type.

    The entity follows the selected branch overlay, or with ``main_only`` its
    owner's Main (another project's records in a cross-project pass).
    ``param_prefix`` names the binds, so two scopes can share one statement.
    """

    all_world = f":{param_prefix}type_scope_all_world"
    type_predicate = (
        f"({all_world} OR {alias}.entity_type "
        f"= ANY(CAST(:{param_prefix}type_scope_comparable AS text[]))) "
        f"AND (NOT {all_world} OR NOT ({alias}.entity_type "
        f"= ANY(CAST(:{param_prefix}type_scope_excluded AS text[]))))"
    )
    visible = (
        main_owned_sql(alias, table="entities")
        if main_only
        else branch_resource_overlay_predicate_sql(alias, resource_kind="entity")
    )
    return f"({type_predicate}) AND {visible}"


def normalize_type(entity_type: str | None) -> str:
    return str(entity_type or "").strip().lower()


def _load_type_graph(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> _ProjectTypeGraph:
    definitions = list_type_definitions(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        include_deprecated=False,
    )
    stratum_by_type: dict[str, str] = {}
    parent_by_type: dict[str, str | None] = {}
    for definition in definitions:
        name = normalize_type(definition.name)
        if not name:
            continue
        stratum_by_type[name] = str(definition.stratum or STRATUM_WORLD)
        parent = normalize_type(definition.parent_type)
        parent_by_type[name] = parent or None
    return _ProjectTypeGraph(
        stratum_by_type=stratum_by_type,
        parent_by_type=parent_by_type,
    )


def _comparable_from_graph(entity_type: str, graph: _ProjectTypeGraph) -> frozenset[str]:
    """The rigid family of a concrete world type within a loaded graph.

    Assumes ``entity_type`` is a registered world type; callers guard the
    pre-stratification, unregistered, and non-world cases.
    """

    root = _dag_root(entity_type, graph.parent_by_type)
    person_like = is_person_like_entity_type(entity_type)
    family = {
        name
        for name, stratum in graph.stratum_by_type.items()
        if stratum == STRATUM_WORLD
        and _dag_root(name, graph.parent_by_type) == root
        and is_person_like_entity_type(name) == person_like
    }
    family.add(entity_type)
    return frozenset(family)


def comparable_entity_types(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type: str,
) -> frozenset[str] | AllWorld:
    """The world-stratum types comparable with ``entity_type`` for blocking.

    Returns :data:`ALL_WORLD` for the ``*`` wildcard scope; otherwise a concrete
    ``frozenset`` (always containing ``entity_type`` itself, unless it is a
    non-world type — then the empty set). See the module docstring for the
    policy and the pre-stratification / unregistered / non-world fallbacks.
    """

    entity_type = normalize_type(entity_type)
    if entity_type == WILDCARD_ENTITY_TYPE:
        return ALL_WORLD
    graph = _load_type_graph(session, tenant_id=tenant_id, project_id=project_id)
    if not graph.stratum_by_type:
        # Pre-stratification: no type registry at all -> same-type-only.
        return frozenset({entity_type})
    stratum = graph.stratum_by_type.get(entity_type)
    if stratum is None:
        # The project has a registry but this type is not in it; its stratum is
        # unknown, so stay conservative and same-type-only.
        return frozenset({entity_type})
    if stratum != STRATUM_WORLD:
        # Operational types never resolve.
        return frozenset()
    return _comparable_from_graph(entity_type, graph)


def world_entity_types(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> frozenset[str]:
    """Every world-stratum type name defined for the project."""

    graph = _load_type_graph(session, tenant_id=tenant_id, project_id=project_id)
    return frozenset(
        name for name, stratum in graph.stratum_by_type.items() if stratum == STRATUM_WORLD
    )


def non_world_entity_types(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> frozenset[str]:
    """Every non-world (operational) type name."""

    graph = _load_type_graph(session, tenant_id=tenant_id, project_id=project_id)
    return frozenset(
        name for name, stratum in graph.stratum_by_type.items() if stratum != STRATUM_WORLD
    )


def world_view_excluded_entity_types(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> frozenset[str]:
    """Type names a world-view reader should exclude.

    Normally the non-world (operational) types - but a fully operational
    project (digital twins) has no world stratum at all, and excluding
    everything would render the ontology invisible in every world
    browser, the workspace gallery, and the network graph. There the
    operational objects ARE the world: exclude nothing.
    """

    graph = _load_type_graph(session, tenant_id=tenant_id, project_id=project_id)
    strata = set(graph.stratum_by_type.values())
    if strata and STRATUM_WORLD not in strata:
        return frozenset()
    return frozenset(
        name for name, stratum in graph.stratum_by_type.items() if stratum != STRATUM_WORLD
    )


def project_is_fully_operational(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> bool:
    """True when every registered type is non-world (operational).

    Digital-twin projects model their entire world as operational
    objects; for them a world-only view that excludes every operational
    type would show an empty ontology, so world-view readers use this to
    fall back to all strata."""

    graph = _load_type_graph(session, tenant_id=tenant_id, project_id=project_id)
    strata = set(graph.stratum_by_type.values())
    return bool(strata) and STRATUM_WORLD not in strata


def is_world_entity_type(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type: str,
) -> bool:
    """Whether ``entity_type`` may resolve at all.

    Unregistered types are treated as world (backward-compatible: a project with
    no stratum data resolves every type as before). Only an explicit non-world
    stratum makes a type ineligible.
    """

    entity_type = normalize_type(entity_type)
    if entity_type == WILDCARD_ENTITY_TYPE:
        return True
    graph = _load_type_graph(session, tenant_id=tenant_id, project_id=project_id)
    stratum = graph.stratum_by_type.get(entity_type)
    return stratum is None or stratum == STRATUM_WORLD


def single_type_scope(entity_type: str) -> TypeCandidateScope:
    """The scope of one type compared only with itself."""

    return TypeCandidateScope(
        all_world=False,
        comparable=(normalize_type(entity_type),),
        excluded_non_world=(),
        is_empty=False,
    )


def candidate_type_scope(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type: str,
) -> TypeCandidateScope:
    """Resolve a run's :class:`TypeCandidateScope` in a single graph load."""

    normalized = normalize_type(entity_type)
    graph = _load_type_graph(session, tenant_id=tenant_id, project_id=project_id)
    if normalized == WILDCARD_ENTITY_TYPE:
        excluded = tuple(
            sorted(
                name for name, stratum in graph.stratum_by_type.items() if stratum != STRATUM_WORLD
            )
        )
        return TypeCandidateScope(
            all_world=True,
            comparable=(),
            excluded_non_world=excluded,
            is_empty=False,
        )
    if not graph.stratum_by_type:
        return single_type_scope(normalized)
    stratum = graph.stratum_by_type.get(normalized)
    if stratum is None:
        return single_type_scope(normalized)
    if stratum != STRATUM_WORLD:
        return TypeCandidateScope(
            all_world=False,
            comparable=(),
            excluded_non_world=(),
            is_empty=True,
        )
    comparable = tuple(sorted(_comparable_from_graph(normalized, graph)))
    return TypeCandidateScope(
        all_world=False,
        comparable=comparable,
        excluded_non_world=(),
        is_empty=False,
    )


def same_rigid_family(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    left_entity_type: str,
    right_entity_type: str,
) -> bool:
    """Whether two types may merge (same rigid family, both world).

    Used by the commit-merge guard: a merge across types is allowed within one
    family (the specialization / same-entity outcome) but blocked across
    families. Identical types are always in the same family. Pre-stratification
    / unregistered types are same-family only with themselves.
    """

    left = normalize_type(left_entity_type)
    right = normalize_type(right_entity_type)
    if left == right:
        return True
    comparable = comparable_entity_types(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type=left,
    )
    if isinstance(comparable, AllWorld):
        return True
    return right in comparable


def rigid_family_keys(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_types: set[str],
) -> dict[str, tuple[str, bool] | None]:
    """Return comparable-family keys without reloading the type graph per pair.

    Unknown legacy types remain same-type-only. Explicit non-world types map to
    ``None`` and therefore cannot auto-merge.
    """

    graph = _load_type_graph(session, tenant_id=tenant_id, project_id=project_id)
    keys: dict[str, tuple[str, bool] | None] = {}
    for raw_type in entity_types:
        entity_type = normalize_type(raw_type)
        stratum = graph.stratum_by_type.get(entity_type)
        if stratum is not None and stratum != STRATUM_WORLD:
            keys[raw_type] = None
            continue
        root = (
            _dag_root(entity_type, graph.parent_by_type)
            if stratum == STRATUM_WORLD
            else f"__legacy__:{entity_type}"
        )
        keys[raw_type] = (root, is_person_like_entity_type(entity_type))
    return keys


def rigid_type_depths(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_types: set[str],
) -> dict[str, int]:
    """Return parent-DAG depth so canonical selection preserves specificity."""

    graph = _load_type_graph(session, tenant_id=tenant_id, project_id=project_id)
    return depths_from_parent_map(graph.parent_by_type, entity_types)


def type_ranking_inputs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_types: set[str],
) -> tuple[dict[str, str | None], dict[str, int]]:
    """The parent map and the depths of ``entity_types``, from one load of the type graph."""

    graph = _load_type_graph(session, tenant_id=tenant_id, project_id=project_id)
    return dict(graph.parent_by_type), depths_from_parent_map(graph.parent_by_type, entity_types)


def entity_type_parent_map(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> dict[str, str | None]:
    """Return the active project type DAG as normalized child-to-parent names."""

    return dict(
        _load_type_graph(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
        ).parent_by_type
    )


__all__ = [
    "ALL_WORLD",
    "WILDCARD_ENTITY_TYPE",
    "AllWorld",
    "TypeCandidateScope",
    "candidate_type_scope",
    "entity_type_parent_map",
    "normalize_type",
    "comparable_entity_types",
    "is_world_entity_type",
    "non_world_entity_types",
    "rigid_family_keys",
    "rigid_type_depths",
    "same_rigid_family",
    "single_type_scope",
    "same_or_descendant_type",
    "type_ranking_inputs",
    "type_scope_predicate",
    "world_entity_types",
]
