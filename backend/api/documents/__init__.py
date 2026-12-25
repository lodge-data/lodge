"""Document API routes."""

from fastapi import APIRouter

from backend.api.documents.chunks import create_chunk, list_chunks
from backend.api.documents.chunks import router as chunks_router
from backend.api.documents.common import verify_document_access
from backend.api.documents.crud import (
    create_document,
    delete_document,
    get_document,
    list_documents,
    restore_document,
    update_document,
)
from backend.api.documents.crud import router as crud_router
from backend.api.documents.elements import list_elements
from backend.api.documents.elements import router as elements_router
from backend.api.documents.original import get_document_original
from backend.api.documents.original import router as original_router
from backend.api.documents.pages import get_document_page, verify_quote
from backend.api.documents.pages import router as pages_router
from backend.modules.object_storage import get_object_storage

router = APIRouter(tags=["documents"])
router.include_router(crud_router, prefix="/documents")
router.include_router(original_router, prefix="/documents")
router.include_router(chunks_router, prefix="/documents")
router.include_router(elements_router, prefix="/documents")
router.include_router(pages_router, prefix="/documents")

__all__ = [
    "create_chunk",
    "create_document",
    "delete_document",
    "get_document",
    "get_document_original",
    "get_document_page",
    "get_object_storage",
    "list_chunks",
    "list_documents",
    "list_elements",
    "restore_document",
    "router",
    "update_document",
    "verify_document_access",
    "verify_quote",
]
