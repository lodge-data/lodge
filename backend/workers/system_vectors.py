"""Owner-role vectors are usable only during a reviewed system worker job."""

from sqlalchemy.engine import make_url

from backend.config import settings
from backend.core.db.async_access import setup_access_connection
from backend.core.db.role_validation import ROLE_STATE_SQL, validate_role_state
from backend.core.db.urls import owner_database_url
from backend.core.vectors.pgvector import PgVectorStore
from backend.workers.access_context import require_system_access


def create_system_vector_store() -> PgVectorStore:
    require_system_access()
    url = make_url(owner_database_url()).set(drivername="postgresql")
    return SystemVectorStore(
        connection_string=url.render_as_string(hide_password=False),
        min_size=settings.worker_vector_pool_min_size,
        max_size=settings.worker_vector_pool_max_size,
    )


async def setup_system_vector_connection(connection) -> None:
    require_system_access()
    state = await connection.fetchrow(ROLE_STATE_SQL)
    if state is None:
        raise RuntimeError("cannot verify system vector database role")
    validate_role_state(tuple(state), system=True)
    await setup_access_connection(connection)


class SystemVectorStore(PgVectorStore):
    async def _get_pool(self):
        require_system_access()
        return await super()._get_pool()

    def _connection_setup(self):
        return setup_system_vector_connection

    def _connection_init(self):
        return setup_system_vector_connection
