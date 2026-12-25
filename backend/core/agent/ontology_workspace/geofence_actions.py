"""Agent actions for geofences.

Every one of these calls the SAME service the HTTP route calls
(``modules/ontology/geo/geofences``), so a fence an agent drew and a fence an
operator drew are the same object with the same properties, the same placement
row and the same operational state. A second creation path here would be a
second decoder, a second stratum decision and a second chance to forget the
state ignition -- and the divergence would only surface as a fence that renders
but never fires.

``list_geofences`` is a read and is deliberately absent from
``GEOFENCE_MUTATION_ACTIONS``. Listing is how the agent finds the
``geofence_id`` a zone rule needs; classing it as a mutation would make the
loop demand provenance for a listing and prompt the operator to approve one.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.modules.ontology.geo.geofences import (
    GEOFENCE_ZONE_KINDS,
    GeofenceError,
    archive_geofence,
    create_geofence,
    geofence_payload,
    list_geofences,
)
from backend.modules.ontology.geo.polygon import (
    PolygonError,
    PolygonSupportUnavailableError,
    decode_request_polygon,
)


def create_geofence_action(self: Any, tool_input: dict[str, Any]) -> dict[str, Any]:
    """Promote a drawn ring into a named zone object."""
    from backend.core.agent.provenance import provenance_marker

    boundary = tool_input.get("boundary")
    if not isinstance(boundary, (dict, str)):
        return {
            "ok": False,
            "error": "boundary must be a GeoJSON Polygon or MultiPolygon object",
        }
    zone_kind = str(tool_input.get("zone_kind") or "").strip()
    if zone_kind not in GEOFENCE_ZONE_KINDS:
        return {"ok": False, "error": f"zone_kind must be one of {', '.join(GEOFENCE_ZONE_KINDS)}"}

    try:
        polygon = decode_request_polygon(boundary)
    except PolygonError as exc:
        return {"ok": False, "error": str(exc)}
    except PolygonSupportUnavailableError as exc:
        return {"ok": False, "error": str(exc)}

    with self._session_factory() as session:
        # Admin, matching every other authoring action on this tool: a fence is
        # a definition an operator's rules will act on, not a query.
        self._require_write_access(session, required_capability="ontology.workspace.administer")
        project = self._project(session)
        try:
            entity = create_geofence(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                name=str(tool_input.get("name") or ""),
                polygon=polygon,
                zone_kind=zone_kind,
                notes=tool_input.get("notes"),
                actor_id=self._user_id,
            )
        except GeofenceError as exc:
            return {"ok": False, "error": str(exc)}
        workspace = self._anchor_workspace(session, tool_input)
        recorded = self._record_workspace_action(
            session,
            workspace,
            action="create_geofence",
            extra={
                "geofence_id": str(entity.id),
                "zone_kind": zone_kind,
                "vertex_count": polygon.vertex_count,
                "polygon_repaired": polygon.repaired,
            },
        )
        session.commit()
        session.refresh(entity)
        payload = geofence_payload(session, entity)
    return provenance_marker({"ok": True, "geofence": payload}, records=1 if recorded else 0)


def list_geofences_action(self: Any, tool_input: dict[str, Any]) -> dict[str, Any]:
    """The project's zones. A pure read; this is how a rule finds its fence."""
    with self._session_factory() as session:
        self._require_write_access(session, required_capability="ontology.workspace.read")
        project = self._project(session)
        rows = list_geofences(
            session,
            project_id=project.id,
            include_archived=tool_input.get("include_archived") is True,
        )
        payloads = [geofence_payload(session, row) for row in rows]
    return {"ok": True, "geofences": payloads, "count": len(payloads)}


def archive_geofence_action(self: Any, tool_input: dict[str, Any]) -> dict[str, Any]:
    """Retire a zone. Its rules stop firing because it stops being swept."""
    from backend.core.agent.provenance import provenance_marker

    try:
        geofence_id = uuid.UUID(str(tool_input.get("geofence_id")))
    except (TypeError, ValueError):
        return {"ok": False, "error": "geofence_id must be a UUID"}

    with self._session_factory() as session:
        self._require_write_access(session, required_capability="ontology.workspace.administer")
        project = self._project(session)
        try:
            entity = archive_geofence(
                session,
                project_id=project.id,
                geofence_id=geofence_id,
                actor_id=self._user_id,
            )
        except GeofenceError as exc:
            return {"ok": False, "error": str(exc)}
        workspace = self._anchor_workspace(session, tool_input)
        recorded = self._record_workspace_action(
            session,
            workspace,
            action="archive_geofence",
            extra={"geofence_id": str(entity.id)},
        )
        session.commit()
        session.refresh(entity)
        payload = geofence_payload(session, entity)
    return provenance_marker({"ok": True, "geofence": payload}, records=1 if recorded else 0)


__all__ = ["archive_geofence_action", "create_geofence_action", "list_geofences_action"]
