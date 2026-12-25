"""High-fidelity PDF transcription with a vision-capable Codex model.

The extractor processes independent pages with bounded parallelism, asks Codex
for a complete visual transcription, optionally verifies that transcription in
a second independent turn, and checkpoints every completed page as a
``DocumentElement``. A cancelled or interrupted connector sync therefore
resumes with only the missing pages instead of paying to transcribe the
document again.
"""

from __future__ import annotations

import asyncio
import io
import logging
import uuid
from collections.abc import Callable
from hashlib import sha256
from typing import Any, cast

from sqlmodel import Session

from backend.core.ingestion.codex_pdf_checkpoints import (
    load_page_checkpoints,
    save_page_checkpoint,
)
from backend.core.ingestion.codex_pdf_contract import (
    CODEX_VISION_PROMPT_VERSION,
    CodexVisionPolicy,
    codex_vision_policy,
)
from backend.core.ingestion.codex_pdf_requests import extract_page, verify_page
from backend.core.ingestion.extraction_capacity import extraction_slot
from backend.core.ingestion.partition_types import Chunk, Element, PartitionResult
from backend.core.ingestion.pdf_fallback import scrub_pg_unsafe
from backend.core.llm.client import make_async_chat_client
from backend.core.llm.dispatch import get_codex_vision_agent

logger = logging.getLogger(__name__)


class CodexVisionExtractionError(RuntimeError):
    """The visual extraction could not produce a complete document."""


class CodexVisionExtractionCancelled(CodexVisionExtractionError):
    """The operator cancelled visual extraction."""


async def partition_pdf_with_codex_vision(
    data: bytes,
    filename: str,
    *,
    document_id: uuid.UUID,
    session_factory: Callable[[], Session],
    policy: CodexVisionPolicy,
    count_tokens: Callable[[str], int],
    chunk_page_elements: Callable[..., list[Chunk]],
    chunk_size_tokens: int,
    chunk_overlap_tokens: int,
    should_cancel: Callable[[], bool] | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> PartitionResult:
    """Transcribe a PDF visually and return page-mapped chunks.

    Each page is durable as soon as it completes. The checkpoint identity
    includes the source bytes, prompt version, model and rendering policy so
    stale outputs are never silently reused.
    """

    if not policy.enabled:
        raise ValueError("Codex vision extraction must be explicitly enabled")
    page_count = _pdf_page_count(data, filename)
    if page_count == 0:
        raise CodexVisionExtractionError("PDF has no pages")

    try:
        with session_factory() as session:
            agent = get_codex_vision_agent(session, policy.model)
    except RuntimeError as exc:
        raise CodexVisionExtractionError(str(exc)) from exc
    if agent.provider != "chatgpt_codex":
        raise CodexVisionExtractionError(
            "A vision-capable ChatGPT Codex model is required for visual extraction"
        )
    client = make_async_chat_client(agent)
    source_hash = sha256(data).hexdigest()
    completed = load_page_checkpoints(
        session_factory=session_factory,
        document_id=document_id,
        source_hash=source_hash,
        model=agent.model,
        policy=policy,
    )

    elements_by_page = dict(completed)
    for pages_completed, (page_number, checkpoint) in enumerate(sorted(completed.items()), start=1):
        _raise_if_cancelled(should_cancel)
        _notify_progress(
            on_progress,
            page_number=page_number,
            page_count=page_count,
            pages_completed=pages_completed,
            status="checkpoint_reused",
        )

    missing_pages = [
        page_number
        for page_number in range(1, page_count + 1)
        if page_number not in elements_by_page
    ]
    await _process_missing_pages(
        page_numbers=missing_pages,
        destination=elements_by_page,
        data=data,
        filename=filename,
        page_count=page_count,
        source_hash=source_hash,
        client=client,
        model=agent.model,
        provider=agent.provider,
        policy=policy,
        document_id=document_id,
        session_factory=session_factory,
        should_cancel=should_cancel,
        on_progress=on_progress,
    )

    elements = [elements_by_page[page_number] for page_number in range(1, page_count + 1)]
    review_pages = [
        element.page_number
        for element in elements
        if element.metadata_json.get("needs_review") is True and element.page_number is not None
    ]

    chunks = chunk_page_elements(
        elements,
        chunk_size_tokens=chunk_size_tokens,
        chunk_overlap_tokens=chunk_overlap_tokens,
        count_tokens=count_tokens,
        chunking_strategy="codex_vision_page_text",
    )
    return PartitionResult(
        elements=elements,
        chunks=chunks,
        metadata_json={
            "structure_summary": {
                "parser": "codex_vision",
                "element_count": len(elements),
                "chunk_count": len(chunks),
                "page_count": page_count,
                "review_page_count": len(review_pages),
                "review_pages": review_pages,
                "model": agent.model,
                "parallel_pages": policy.parallel_pages,
                "prompt_version": CODEX_VISION_PROMPT_VERSION,
            }
        },
    )


async def _process_missing_pages(
    *,
    page_numbers: list[int],
    destination: dict[int, Element],
    data: bytes,
    filename: str,
    page_count: int,
    source_hash: str,
    client: Any,
    model: str,
    provider: str,
    policy: CodexVisionPolicy,
    document_id: uuid.UUID,
    session_factory: Callable[[], Session],
    should_cancel: Callable[[], bool] | None,
    on_progress: Callable[[dict[str, Any]], None] | None,
) -> None:
    if not page_numbers:
        return

    remaining: asyncio.Queue[int] = asyncio.Queue()
    for page_number in page_numbers:
        remaining.put_nowait(page_number)

    async def worker() -> None:
        while True:
            try:
                page_number = remaining.get_nowait()
            except asyncio.QueueEmpty:
                return
            _raise_if_cancelled(should_cancel)
            async with extraction_slot():
                element = await _transcribe_page(
                    data=data,
                    filename=filename,
                    page_number=page_number,
                    page_count=page_count,
                    source_hash=source_hash,
                    client=client,
                    model=model,
                    provider=provider,
                    policy=policy,
                    should_cancel=should_cancel,
                )
            try:
                persisted_element = save_page_checkpoint(
                    session_factory=session_factory,
                    document_id=document_id,
                    element=element,
                )
            except Exception as exc:
                raise CodexVisionExtractionError(
                    f"Could not persist page {page_number} checkpoint: {type(exc).__name__}: {exc}"
                ) from exc
            destination[page_number] = persisted_element
            _notify_progress(
                on_progress,
                page_number=page_number,
                page_count=page_count,
                pages_completed=len(destination),
                status=(
                    "needs_review"
                    if persisted_element.metadata_json.get("needs_review") is True
                    else "complete"
                ),
            )

    tasks = [
        asyncio.create_task(worker()) for _ in range(min(policy.parallel_pages, len(page_numbers)))
    ]
    try:
        await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


async def _transcribe_page(
    *,
    data: bytes,
    filename: str,
    page_number: int,
    page_count: int,
    source_hash: str,
    client: Any,
    model: str,
    provider: str,
    policy: CodexVisionPolicy,
    should_cancel: Callable[[], bool] | None,
) -> Element:
    image_bytes = await asyncio.to_thread(_render_pdf_page, data, page_number, policy.dpi)
    image_hash = sha256(image_bytes).hexdigest()
    uniform_page = _uniform_page_element(
        image_bytes=image_bytes,
        image_hash=image_hash,
        page_number=page_number,
        page_count=page_count,
        source_hash=source_hash,
        model=model,
        provider=provider,
        policy=policy,
    )
    if uniform_page is not None:
        return uniform_page
    try:
        extracted, extraction_raw, extraction_response_id = await extract_page(
            client=client,
            model=model,
            filename=filename,
            page_number=page_number,
            page_count=page_count,
            image_bytes=image_bytes,
            detail=policy.detail,
            check_cancelled=lambda: _raise_if_cancelled(should_cancel),
        )
    except CodexVisionExtractionCancelled:
        raise
    except CodexVisionExtractionError:
        raise
    except Exception as exc:
        raise CodexVisionExtractionError(
            f"Codex transcription failed for page {page_number}: {type(exc).__name__}: {exc}"
        ) from exc

    verification_raw: str | None = None
    verification_response_id: str | None = None
    requires_verification = policy.verification == "all" or bool(extracted["needs_review"])
    if requires_verification:
        try:
            verified, verification_raw, verification_response_id = await verify_page(
                client=client,
                model=model,
                filename=filename,
                page_number=page_number,
                page_count=page_count,
                image_bytes=image_bytes,
                detail=policy.detail,
                transcription=str(extracted["transcription"]),
                check_cancelled=lambda: _raise_if_cancelled(should_cancel),
            )
        except CodexVisionExtractionCancelled:
            raise
        except CodexVisionExtractionError:
            raise
        except Exception as exc:
            raise CodexVisionExtractionError(
                f"Codex verification failed for page {page_number}: {type(exc).__name__}: {exc}"
            ) from exc
        final_text = scrub_pg_unsafe(str(verified["corrected_transcription"])).strip()
        issues = [str(value) for value in verified["issues"]]
        needs_review = bool(verified["needs_review"])
    else:
        final_text = scrub_pg_unsafe(str(extracted["transcription"])).strip()
        issues = [str(value) for value in extracted["uncertainties"]]
        needs_review = bool(extracted["needs_review"])

    if not final_text:
        raise CodexVisionExtractionError(
            f"Codex returned an empty transcription for page {page_number}"
        )
    return Element(
        element_id=f"codex-vision-page-{page_number}",
        index=page_number - 1,
        element_type="PageTranscription",
        text=final_text,
        text_as_html=None,
        parent_element_id=None,
        section_path=[],
        page_number=page_number,
        metadata_json={
            "source": "codex_vision",
            "page_number": page_number,
            "page_count": page_count,
            "source_content_sha256": source_hash,
            "rendered_page_sha256": image_hash,
            "prompt_version": CODEX_VISION_PROMPT_VERSION,
            "model": model,
            "provider": provider,
            "detail": policy.detail,
            "dpi": policy.dpi,
            "verification": policy.verification,
            "verified": requires_verification,
            "needs_review": needs_review,
            "review_issues": issues,
            "blocks": extracted["blocks"],
            "raw_extraction_response": extraction_raw,
            "extraction_response_id": extraction_response_id,
            "raw_verification_response": verification_raw,
            "verification_response_id": verification_response_id,
        },
    )


def _pdf_page_count(data: bytes, filename: str) -> int:
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            reader.decrypt("")
        return len(reader.pages)
    except Exception as exc:
        raise CodexVisionExtractionError(f"Could not open {filename}: {exc}") from exc


def _render_pdf_page(data: bytes, page_number: int, dpi: int) -> bytes:
    try:
        from pdf2image import convert_from_bytes

        images = convert_from_bytes(
            data,
            dpi=dpi,
            first_page=page_number,
            last_page=page_number,
            fmt="png",
            thread_count=1,
        )
    except Exception as exc:
        raise CodexVisionExtractionError(f"Could not render PDF page {page_number}: {exc}") from exc
    if len(images) != 1:
        raise CodexVisionExtractionError(
            f"PDF renderer returned {len(images)} images for page {page_number}"
        )
    output = io.BytesIO()
    images[0].save(output, format="PNG")
    return output.getvalue()


def _uniform_page_element(
    *,
    image_bytes: bytes,
    image_hash: str,
    page_number: int,
    page_count: int,
    source_hash: str,
    model: str,
    provider: str,
    policy: CodexVisionPolicy,
) -> Element | None:
    try:
        from PIL import Image

        with Image.open(io.BytesIO(image_bytes)) as image:
            extrema = cast(
                tuple[tuple[int, int], tuple[int, int], tuple[int, int]],
                image.convert("RGB").getextrema(),
            )
    except Exception:
        return None
    if any(low != high for low, high in extrema):
        return None

    issue = "Rendered page is pixel-uniform; no visible content is available to transcribe."
    return Element(
        element_id=f"codex-vision-page-{page_number}",
        index=page_number - 1,
        element_type="PageTranscription",
        text=f"[Page {page_number}: {issue}]",
        text_as_html=None,
        parent_element_id=None,
        section_path=[],
        page_number=page_number,
        metadata_json={
            "source": "codex_vision",
            "page_number": page_number,
            "page_count": page_count,
            "source_content_sha256": source_hash,
            "rendered_page_sha256": image_hash,
            "prompt_version": CODEX_VISION_PROMPT_VERSION,
            "model": model,
            "provider": provider,
            "detail": policy.detail,
            "dpi": policy.dpi,
            "verification": policy.verification,
            "verified": False,
            "needs_review": True,
            "review_issues": [issue],
            "blocks": [],
            "raw_extraction_response": None,
            "extraction_response_id": None,
            "raw_verification_response": None,
            "verification_response_id": None,
            "uniform_page_detected": True,
        },
    )


def _raise_if_cancelled(should_cancel: Callable[[], bool] | None) -> None:
    if should_cancel is not None and should_cancel():
        raise CodexVisionExtractionCancelled("Codex visual extraction cancelled")


def _notify_progress(
    callback: Callable[[dict[str, Any]], None] | None,
    *,
    page_number: int,
    page_count: int,
    pages_completed: int,
    status: str,
) -> None:
    if callback is not None:
        callback(
            {
                "phase": "codex_visual_extraction",
                "page_number": page_number,
                "page_count": page_count,
                "pages_completed": pages_completed,
                "status": status,
            }
        )


__all__ = [
    "CODEX_VISION_PROMPT_VERSION",
    "CodexVisionExtractionCancelled",
    "CodexVisionExtractionError",
    "CodexVisionPolicy",
    "codex_vision_policy",
    "partition_pdf_with_codex_vision",
]
