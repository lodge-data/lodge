"""Carry an artifact request's authority identity through the worker queue.

The builders pack only universally open records. Their metadata and queued
requests retain the source clock and requesting principal cache tag. The clock
changes whenever topology or admission changes. No source values or grants are stored.
"""

from backend.core.network.projections.binary.exclusion import (
    ArtifactExclusion,
    artifact_source_identity,
    projection_artifact_exclusion,
)

_KEY = "_access_identity"


def request_access_spec(session, projection) -> dict:
    exclusion = projection_artifact_exclusion(session, projection=projection)
    if not exclusion.token:
        return {}
    # The token alone identifies the exact source state. Whether counts have
    # already been calculated must not create another queued request identity.
    return {_KEY: {"token": exclusion.token}}


def request_exclusion(session, request, projection) -> ArtifactExclusion:
    current = projection_artifact_exclusion(session, projection=projection)
    stored = request.filters_json.get(_KEY)
    if not current.token:
        return current
    if not isinstance(stored, dict):
        raise ValueError("Graph access changed; request this graph again")
    token = stored.get("token")
    if not isinstance(token, str) or artifact_source_identity(token) != artifact_source_identity(
        current.token
    ):
        raise ValueError("Graph access changed; request this graph again")
    if not current.counts_known:
        raise ValueError("Graph artifact worker requires exact population counts")
    return ArtifactExclusion(token=token, count=current.count, edge_count=current.edge_count)
