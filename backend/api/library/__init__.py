"""Project Library: the folder tree, trash, stars, shortcuts and folder access."""

from backend.api.library.access import router as access_router
from backend.api.library.browse import router as browse_router
from backend.api.library.downloads import router as downloads_router
from backend.api.library.mine import router as mine_router
from backend.api.library.moves import router as moves_router
from backend.api.library.personal import router as personal_router
from backend.api.library.structure import router as structure_router
from backend.api.library.transfers import router as transfers_router
from backend.api.library.undo import router as undo_router

routers = (
    browse_router,
    mine_router,
    structure_router,
    moves_router,
    personal_router,
    access_router,
    undo_router,
    transfers_router,
    downloads_router,
)
