"""Opaque shared freshness for projections built from restricted project sources."""

import hashlib
import uuid

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session

from backend.core.network.projections.contracts import (
    NETWORK_GRAPH_LAYOUT_ALGORITHM,
    NETWORK_GRAPH_RANKING_CONTRACT,
)
from backend.core.network.projections.layer_scope import current_graph_layer
from backend.core.network.projections.sql.foreign import _DECLARED_SQL
from backend.core.ontology.logical_relationships import NETWORK_RELATIONSHIP_CONTRACT

#: The project's own source digest. Only the graph digest also reads foreign owners.
_SOURCE_DIGEST_SQL = text("SELECT lodge_network_graph_source_digest(:project_id,:branch,:mode)")

#: The graph digest with what it reads from foreign projects, in the same statement.
#:
#: A projection draws the foreign endpoints of its links, so a change in the project
#: that owns them makes it stale (rule 6). Only the graph digest reads them:
#: structural and geographic inputs belong to the project itself. Each owner
#: contributes its live Main entities and its active revision, the two inputs the
#: projection takes from it. The owners are the ones ``foreign_scope`` reads, found in
#: this statement so a project without cross-project types or links pays no extra
#: round trip and its digest is unchanged.
_GRAPH_DIGEST_SQL = text(
    f"""
    WITH declared AS MATERIALIZED ({_DECLARED_SQL.text})
    SELECT lodge_network_graph_source_digest(:project_id,:branch,:mode),
           ARRAY(SELECT CAST(declared.id AS text) FROM declared ORDER BY declared.id),
           ARRAY(SELECT lodge_network_graph_foreign_digest(:project_id, declared.id)
                 FROM declared ORDER BY declared.id)
    """
).bindparams(bindparam("project_id", type_=PG_UUID(as_uuid=True)))


def _digests(
    session: Session, project_id: uuid.UUID, branch_id: uuid.UUID | None, mode: str
) -> tuple[object, tuple[str, ...]]:
    """The project's source digest and, for the graph, one entry per foreign owner."""

    params = {"project_id": project_id, "branch": branch_id, "mode": mode}
    if mode != "graph":
        return session.execute(_SOURCE_DIGEST_SQL, params).scalar_one(), ()
    digest, owners, owner_digests = session.execute(_GRAPH_DIGEST_SQL, params).one()
    foreign = tuple(
        f"foreign:{owner_id}:{owner_digest}"
        for owner_id, owner_digest in zip(owners, owner_digests, strict=True)
    )
    return digest, foreign


def source_signature(
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    branch_id: uuid.UUID | None,
    mode: str,
    version: int = 0,
) -> str:
    digest, foreign = _digests(session, project_id, branch_id, mode)
    if digest is None:
        raise ValueError("Project graph freshness is unavailable")
    payload: tuple[str, ...] = (
        str(digest),
        str(tenant_id or ""),
        current_graph_layer().value,
        mode,
        str(version),
    )
    payload += foreign
    if mode != "geo":
        payload += (
            NETWORK_RELATIONSHIP_CONTRACT,
            NETWORK_GRAPH_LAYOUT_ALGORITHM,
            NETWORK_GRAPH_RANKING_CONTRACT,
        )
    return hashlib.sha256("|".join(payload).encode()).hexdigest()
