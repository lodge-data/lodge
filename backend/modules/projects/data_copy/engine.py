"""Copy what a person put into a template project, alongside its definition.

``copy_project_definition(..., with_data=True)`` drives this module:
``prepare_data_copy`` reads the template's data and gives every copied file,
document, chunk and record its id before any definition is copied, so a
function, app or record that names one of them names its copy.
``copy_template_data`` then writes the data, after the definitions it depends
on (entity types for records, tables for rows).
"""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets.network_graph_projection import (
    refresh_network_projection_after_write,
)
from backend.modules.projects.data_copy.folders import place_in_template_folders
from backend.modules.projects.data_copy.graph import COPY_TRIGGER, copy_graph
from backend.modules.projects.data_copy.records import copy_documents, copy_files, copy_overlays
from backend.modules.projects.data_copy.snapshot import TemplateData, read_template_data
from backend.modules.projects.definition_copy.ids import IdMap
from backend.modules.projects.definition_copy.report import CopyReport


def prepare_data_copy(session: Session, *, source: Project, ids: IdMap) -> TemplateData:
    """Read the template's data and assign its copies' ids up front."""
    data = read_template_data(session, source)
    for template_id in data.copied_ids():
        ids.add(template_id, uuid.uuid4())
    return data


def copy_template_data(
    session: Session,
    *,
    data: TemplateData,
    ids: IdMap,
    source: Project,
    target: Project,
    actor_id: uuid.UUID | None,
    report: CopyReport,
) -> None:
    """Write the template's data into ``target``. Does not commit.

    Runs in the copy's tenant and on Main, after every definition is copied.
    """
    files = copy_files(
        session, files=data.files, ids=ids, source=source, target=target, actor_id=actor_id
    )
    copy_documents(
        session,
        documents=data.documents,
        chunk_ids=data.chunk_ids,
        ids=ids,
        source=source,
        target=target,
    )
    copy_graph(session, data=data, ids=ids, target=target, actor_id=actor_id)
    copy_overlays(
        session, overlays=data.overlays, files=files, ids=ids, target=target, actor_id=actor_id
    )
    placed = place_in_template_folders(
        session, folder_paths=data.folder_paths, ids=ids, target=target, actor_id=actor_id
    )
    counts = {
        "files": len(data.files),
        "documents": len(data.documents),
        "entities": len(data.entities),
        "profiles": len(data.profiles),
        "relationships": len(data.relationships),
        "observations": len(data.observations),
        "citations": len(data.citations),
        "map_overlays": len(data.overlays),
        "placed_in_folders": placed,
    }
    report.created.update({kind: count for kind, count in counts.items() if count})
    if data.entities or data.relationships:
        # The map and graph draw from a precomputed projection; queue its
        # rebuild so the copied records appear without a manual rebuild.
        refresh_network_projection_after_write(session, project_id=target.id, source=COPY_TRIGGER)


__all__ = ["copy_template_data", "prepare_data_copy"]
