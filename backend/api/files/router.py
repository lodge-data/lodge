"""Project file asset router."""

from __future__ import annotations

from fastapi import APIRouter

from .chunked_upload import router as chunked_upload_router
from .media import router as media_router
from .promote import router as promote_router
from .read import router as read_router
from .render import router as render_router
from .storyboard import router as storyboard_router
from .upload import router as upload_router
from .upload_checksums import router as upload_checksums_router
from .upload_finalization import router as upload_finalization_router
from .upload_session_list import router as upload_session_list_router

router = APIRouter(prefix="/projects/{project_id}/files", tags=["files"])
router.include_router(upload_router)
router.include_router(chunked_upload_router)
router.include_router(upload_finalization_router)
router.include_router(upload_checksums_router)
router.include_router(upload_session_list_router)
router.include_router(read_router)
router.include_router(media_router)
router.include_router(storyboard_router)
router.include_router(render_router)
router.include_router(promote_router)
