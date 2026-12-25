"""Everything from the ontology one app reads, and where each piece comes from.

What the app uses is the union of two kinds of evidence:

* its code: the published bundle and the App Workspace source, scanned for the
  type and property names its SDK reads spell out (``code_scan``);
* its visitors' reads: ``public_app_type_reads``, refreshed by every public read.

A name in code cannot say which project it reads, so it is matched against
every project the app reads that the viewer may open. A recorded read names its
project. Each used type then gets its mappings, tables and upstream chain
(``lineage``) and the open alerts on any asset in that chain.

The viewer's governed session decides every name shown: a project, mapping,
table or upstream asset the viewer cannot read is counted, never named.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.models.workspaces.app_type_reads import (
    READ_ENTITY_TYPE,
    READ_RELATIONSHIP_TYPE,
    PublicAppTypeRead,
)
from backend.modules.activity.attention import AttentionItem
from backend.modules.assets import AssetKind
from backend.modules.lineage.staleness import StalenessStatus, compute_staleness_verdicts
from backend.modules.ontology import effective_ontology
from backend.modules.ontology.project_ontology.extension import ResolvedType
from backend.modules.ontology.read_model_entities import active_entity_counts_by_type
from backend.modules.public_apps.app_data.code_scan import (
    BundleTooLarge,
    CodeNames,
    scan_bundle,
    scan_source_files,
)
from backend.modules.public_apps.app_data.lineage import (
    MappedSource,
    ProjectLineage,
    project_lineage,
)
from backend.modules.public_apps.service import publication_bundle

TypeKind = Literal["entity_type", "relationship_type"]
ProjectRole = Literal["app", "source"]

#: Attention kinds, by the asset kind their ``source_id`` names.
_ATTENTION_ASSET_KINDS: dict[str, str] = {
    "connection": AssetKind.CONNECTOR.value,
    "mapping": AssetKind.TABULAR_ONTOLOGY_MAPPING.value,
    "pipeline": AssetKind.WORKFLOW_AUTOMATION.value,
    "projection": AssetKind.DATATABLE.value,
}


@dataclass(frozen=True)
class ProjectAccess:
    """A project the app reads, as the viewer may see it."""

    project: Project
    role: ProjectRole
    #: Whether the viewer may read this project's ontology and assets.
    readable: bool
    #: The viewer's attention list for the project (empty when not readable).
    attention: tuple[AttentionItem, ...] = ()


@dataclass(frozen=True)
class Alert:
    kind: Literal["failure", "layout", "freshness"]
    label: str
    reason: str | None
    occurred_at: datetime | None


@dataclass(frozen=True)
class PropertyUsage:
    name: str
    display_name: str
    in_code: bool
    last_read_at: datetime | None


@dataclass(frozen=True)
class LinkEnd:
    """One side of a link type: the record type it connects."""

    name: str
    display_name: str
    icon: str | None
    color: str | None


@dataclass(frozen=True)
class TypeUsage:
    kind: TypeKind
    name: str
    display_name: str
    description: str | None
    icon: str | None
    color: str | None
    #: Records of an entity type the viewer may count; ``None`` for link types
    #: and for drilldown reads, which do not count.
    record_count: int | None
    #: The record types a link type connects; ``None`` for entity types.
    link_from: LinkEnd | None
    link_to: LinkEnd | None
    in_code: bool
    last_read_at: datetime | None
    properties: tuple[PropertyUsage, ...]
    sources: tuple[MappedSource, ...]
    withheld_sources: int
    alerts: tuple[Alert, ...]


@dataclass(frozen=True)
class ProjectUsage:
    project_id: uuid.UUID
    #: ``None`` when the viewer may not open the project.
    name: str | None
    role: ProjectRole
    readable: bool
    types: tuple[TypeUsage, ...]


@dataclass(frozen=True, order=True)
class UnmatchedName:
    """A type name in the code that no project the viewer can open defines."""

    kind: TypeKind
    name: str


@dataclass(frozen=True)
class AppDataReport:
    app_name: str
    revision: int | None
    published_at: datetime | None
    bundle_scanned: bool
    first_recorded_at: datetime | None
    projects: tuple[ProjectUsage, ...]
    unmatched: tuple[UnmatchedName, ...]
    lineage_included: bool = True


@dataclass
class _Recorded:
    """Recorded reads of one project: type -> last read, and its properties' last reads."""

    types: dict[tuple[str, str], datetime] = field(default_factory=dict)
    properties: dict[tuple[str, str], dict[str, datetime]] = field(
        default_factory=lambda: defaultdict(dict)
    )


def _code_names(
    session: Session, workspace: AppWorkspace, publication: PublicAppPublication | None
) -> tuple[CodeNames, bool]:
    names = scan_source_files(workspace.source_files or {})
    if publication is None:
        return names, False
    bundle = publication_bundle(
        session, publication_id=publication.id, sha256=publication.bundle_sha256
    )
    if bundle is None:
        return names, False
    try:
        names.update(scan_bundle(bundle.gzip_body))
    except BundleTooLarge:
        return names, False
    return names, True


def _recorded(
    session: Session, publication: PublicAppPublication | None
) -> tuple[dict[uuid.UUID, _Recorded], datetime | None]:
    if publication is None:
        return {}, None
    rows = session.scalars(
        select(PublicAppTypeRead).where(col(PublicAppTypeRead.publication_id) == publication.id)
    ).all()
    by_project: dict[uuid.UUID, _Recorded] = defaultdict(_Recorded)
    for row in rows:
        recorded = by_project[row.read_project_id]
        key = (row.kind, row.type_name)
        if row.property_name:
            recorded.properties[key][row.property_name] = row.last_read_at
        else:
            recorded.types[key] = row.last_read_at
    first = min((row.first_read_at for row in rows), default=None)
    return dict(by_project), first


def _property_names(declared: list[dict]) -> dict[str, str]:
    names = {}
    for item in declared or []:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            names[item["name"]] = str(item.get("display_name") or item.get("label") or item["name"])
    return names


def _properties(
    declared: dict[str, str], code: CodeNames, recorded: dict[str, datetime]
) -> tuple[PropertyUsage, ...]:
    # Visitors choose the names a read carries: only names the ontology defines count.
    used = set(declared) & (code.properties | set(recorded))
    return tuple(
        PropertyUsage(
            name=name,
            display_name=declared.get(name, name),
            in_code=name in code.properties,
            last_read_at=recorded.get(name),
        )
        for name in sorted(used)
    )


def _chain_refs(sources: list[MappedSource]) -> set[tuple[str, uuid.UUID]]:
    refs: set[tuple[str, uuid.UUID]] = set()
    for source in sources:
        refs.add((AssetKind.TABULAR_ONTOLOGY_MAPPING.value, source.mapping_id))
        if source.table is not None:
            refs.add((AssetKind.DATATABLE.value, source.table.id))
        refs |= {(origin.kind, origin.id) for origin in source.origins}
    return refs


def _alerts(
    sources: list[MappedSource],
    attention: tuple[AttentionItem, ...],
    freshness: dict[uuid.UUID, StalenessStatus],
) -> tuple[Alert, ...]:
    refs = _chain_refs(sources)
    alerts: list[Alert] = []
    for item in attention:
        kind = _ATTENTION_ASSET_KINDS.get(item.kind)
        if item.state == "active" and kind and (kind, item.source_id) in refs:
            alerts.append(Alert("failure", item.label or item.kind, item.reason, item.occurred_at))
    for source in sources:
        if source.layout_problem is not None:
            alerts.append(Alert("layout", source.mapping_name, source.layout_problem, None))
        if source.table is None:
            continue
        reason = _FRESHNESS_REASONS.get(freshness.get(source.table.id))
        if reason is not None:
            alerts.append(Alert("freshness", source.table.name, reason, None))
    return tuple(dict.fromkeys(alerts))


_FRESHNESS_REASONS: dict[StalenessStatus | None, str] = {
    StalenessStatus.STALE: "Newer source data has not been loaded.",
    StalenessStatus.UPSTREAM_PENDING: (
        "An earlier step has newer data that has not reached this table."
    ),
}


def _freshness(
    session: Session, project: Project, lineage: ProjectLineage
) -> dict[uuid.UUID, StalenessStatus]:
    refs = [(AssetKind.DATATABLE.value, table.id) for table in lineage.tables]
    verdicts = compute_staleness_verdicts(session, refs, tenant_id=project.tenant_id)
    return {ref[1]: verdict.status for ref, verdict in verdicts.items()}


def _link_end(name: object, entity_types: dict[str, ResolvedType]) -> LinkEnd | None:
    """The record type on one side of a link, as this project defines it."""
    if not isinstance(name, str) or name == "*":
        return None
    definition = entity_types.get(name)
    if definition is None:
        return LinkEnd(name=name, display_name=name, icon=None, color=None)
    return LinkEnd(
        name=name,
        display_name=definition.display_name,
        icon=definition.icon,
        color=definition.color,
    )


def _project_usage(
    session: Session,
    access: ProjectAccess,
    code: CodeNames,
    recorded: _Recorded,
    *,
    include_sources: bool = True,
    source_type: str | None = None,
    include_lineage: bool = True,
    source_mapping_id: uuid.UUID | None = None,
    include_counts: bool = True,
) -> tuple[ProjectUsage, set[tuple[TypeKind, str]]]:
    """The types this project's ontology defines that the app uses, and the names it matched."""
    project = access.project
    view = effective_ontology(session, project=project)
    declared: dict[TypeKind, dict[str, ResolvedType]] = {
        READ_ENTITY_TYPE: {t.name: t for t in view.entity_types},
        READ_RELATIONSHIP_TYPE: {t.name: t for t in view.relationship_types},
    }
    in_code: dict[TypeKind, set[str]] = {
        READ_ENTITY_TYPE: code.entity_types,
        READ_RELATIONSHIP_TYPE: code.relationship_types,
    }
    used: dict[TypeKind, set[str]] = {
        kind: set(declared[kind])
        & (
            in_code[kind]
            | {name for (k, name) in recorded.types if k == kind}
            | {name for (k, name) in recorded.properties if k == kind}
        )
        for kind in (READ_ENTITY_TYPE, READ_RELATIONSHIP_TYPE)
    }
    lineage = (
        project_lineage(
            session,
            project,
            include_lineage=include_lineage,
            source_mapping_id=source_mapping_id,
            entity_types=used[READ_ENTITY_TYPE] & {source_type}
            if source_type
            else used[READ_ENTITY_TYPE],
            relationship_types=used[READ_RELATIONSHIP_TYPE] & {source_type}
            if source_type
            else used[READ_RELATIONSHIP_TYPE],
        )
        if include_sources
        else ProjectLineage()
    )
    freshness = _freshness(session, project, lineage) if include_lineage and lineage.tables else {}
    counts = (
        active_entity_counts_by_type(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_types=used[READ_ENTITY_TYPE],
        )
        if include_counts
        else {}
    )
    sources_by_kind = {
        READ_ENTITY_TYPE: lineage.entity_sources,
        READ_RELATIONSHIP_TYPE: lineage.relationship_sources,
    }
    types: list[TypeUsage] = []
    for kind in (READ_ENTITY_TYPE, READ_RELATIONSHIP_TYPE):
        for name in sorted(used[kind]):
            definition = declared[kind][name]
            sources = sources_by_kind[kind].get(name, [])
            is_link = kind == READ_RELATIONSHIP_TYPE
            ends = (
                (
                    _link_end(
                        definition.extras.get("from_entity_type"), declared[READ_ENTITY_TYPE]
                    ),
                    _link_end(definition.extras.get("to_entity_type"), declared[READ_ENTITY_TYPE]),
                )
                if is_link
                else (None, None)
            )
            types.append(
                TypeUsage(
                    kind=kind,
                    name=name,
                    display_name=definition.display_name or name,
                    description=definition.description,
                    icon=definition.icon,
                    color=definition.color,
                    record_count=counts.get(name, 0) if include_counts and not is_link else None,
                    link_from=ends[0],
                    link_to=ends[1],
                    in_code=name in in_code[kind],
                    last_read_at=recorded.types.get((kind, name)),
                    properties=_properties(
                        _property_names(definition.properties or []),
                        code,
                        recorded.properties.get((kind, name), {}),
                    ),
                    sources=tuple(sources),
                    withheld_sources=lineage.withheld_mappings.get((kind, name), 0),
                    alerts=_alerts(sources, access.attention, freshness),
                )
            )
    matched = {(kind, name) for kind in declared for name in set(declared[kind]) & in_code[kind]}
    usage = ProjectUsage(
        project_id=project.id,
        name=project.name,
        role=access.role,
        readable=True,
        types=tuple(types),
    )
    return usage, matched


def app_data_report(
    session: Session,
    *,
    workspace: AppWorkspace,
    publication: PublicAppPublication | None,
    projects: list[ProjectAccess],
    include_sources: bool = True,
    source_type: str | None = None,
    include_lineage: bool = True,
    source_mapping_id: uuid.UUID | None = None,
    include_counts: bool = True,
) -> AppDataReport:
    """The ontology ``workspace``'s app reads from ``projects``, and each piece's sources."""
    code, bundle_scanned = _code_names(session, workspace, publication)
    recorded, first_recorded_at = _recorded(session, publication)
    usages: list[ProjectUsage] = []
    matched: set[tuple[TypeKind, str]] = set()
    for access in projects:
        if not access.readable:
            usages.append(
                ProjectUsage(
                    project_id=access.project.id,
                    name=None,
                    role=access.role,
                    readable=False,
                    types=(),
                )
            )
            continue
        if access.role == "source":
            with selected_branch_scope(None):
                usage, names = _project_usage(
                    session,
                    access,
                    code,
                    recorded.get(access.project.id, _Recorded()),
                    include_sources=include_sources,
                    source_type=source_type,
                    include_lineage=include_lineage,
                    source_mapping_id=source_mapping_id,
                    include_counts=include_counts,
                )
        else:
            usage, names = _project_usage(
                session,
                access,
                code,
                recorded.get(access.project.id, _Recorded()),
                include_sources=include_sources,
                source_type=source_type,
                include_lineage=include_lineage,
                source_mapping_id=source_mapping_id,
                include_counts=include_counts,
            )
        usages.append(usage)
        matched |= names
    in_code: set[tuple[TypeKind, str]] = {(READ_ENTITY_TYPE, n) for n in code.entity_types} | {
        (READ_RELATIONSHIP_TYPE, n) for n in code.relationship_types
    }
    return AppDataReport(
        app_name=workspace.name,
        revision=publication.revision if publication is not None else None,
        published_at=publication.published_at if publication is not None else None,
        bundle_scanned=bundle_scanned,
        first_recorded_at=first_recorded_at,
        projects=tuple(usages),
        unmatched=tuple(UnmatchedName(kind, name) for kind, name in sorted(in_code - matched)),
        lineage_included=include_sources and include_lineage,
    )


__all__ = ["AppDataReport", "ProjectAccess", "TypeKind", "app_data_report"]
