"""Every read a published app may make, as the hosted page's bridge receives it.

The manifest lists these (``public_read_routes``), each with its public path
and the signed-in path the SDK and the embedded network pane request, so the
bridge maps one onto the other without a list of its own.
"""

from __future__ import annotations

from backend.api.public_apps.documents import PUBLIC_DOCUMENT_READS
from backend.api.public_apps.network import PUBLIC_NETWORK_READS
from backend.api.public_apps.ontology import PUBLIC_ONTOLOGY_READS
from backend.api.public_apps.reads import PublicRead, read_routes
from backend.api.public_apps.realtime import realtime_routes

PUBLIC_READS: tuple[PublicRead, ...] = (
    PUBLIC_ONTOLOGY_READS + PUBLIC_NETWORK_READS + PUBLIC_DOCUMENT_READS
)


def public_read_routes() -> list[dict[str, str]]:
    """Method, public path and signed-in path of every public read."""

    return read_routes(PUBLIC_READS) + realtime_routes()


__all__ = ["PUBLIC_READS", "public_read_routes"]
