"""Quote verification against a document page or chunk."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.document_citations.page_text import load_document_pages, load_page_text
from backend.modules.document_citations.verification import (
    MAX_QUOTE_CHARS,
    CitationInputError,
    DocumentQuoteVerifier,
    verify_document_quote,
)
from backend.tests.support.document_citation_fixtures import (
    PAGE_1,
    PAGE_2_BODY,
    PAGE_2_TITLE,
    make_paged_document,
)


def test_page_text_is_elements_in_order_with_offsets(db_session: Session, project: Project) -> None:
    paged = make_paged_document(db_session, project)

    page = load_page_text(db_session, document_id=paged.id, page_number=2)

    assert page is not None
    assert page.text == f"{PAGE_2_TITLE}\n\n{PAGE_2_BODY}"
    assert [(e.element_id, page.text[e.start : e.end]) for e in page.elements] == [
        ("p2-e0", PAGE_2_TITLE),
        ("p2-e1", PAGE_2_BODY),
    ]
    assert load_page_text(db_session, document_id=paged.id, page_number=9) is None
    assert sorted(load_document_pages(db_session, document_id=paged.id)) == [1, 2, 3]


def test_verified_quote_reports_page_and_element_offsets(
    db_session: Session, project: Project
) -> None:
    paged = make_paged_document(db_session, project)

    result = verify_document_quote(
        db_session, document=paged.document, quote="works at Acme Corp", page_number=2
    )

    assert result.status == "verified"
    match = result.match
    assert match is not None
    assert match["element_id"] == "p2-e1"
    assert match["matched_text"] == "works at Acme Corp"
    assert (
        PAGE_2_BODY[match["element_start_offset"] : match["element_end_offset"]]
        == "works at Acme Corp"
    )


def test_normalised_quote_verifies_across_hyphenation_and_curly_quotes(
    db_session: Session, project: Project
) -> None:
    paged = make_paged_document(db_session, project)

    result = verify_document_quote(
        db_session,
        document=paged.document,
        quote='after a recognised "conflict   review".',
        page_number=3,
    )

    assert result.status == "verified"
    assert result.match is not None
    assert result.match["hyphenation"] == "joined"


def test_quote_on_another_page_is_a_mismatch_naming_that_page(
    db_session: Session, project: Project
) -> None:
    paged = make_paged_document(db_session, project)

    result = verify_document_quote(
        db_session, document=paged.document, quote="Beacon LLC hired Jane Roe", page_number=2
    )

    assert result.status == "mismatch"
    assert result.verified is False
    assert result.match is None
    assert result.found_on_pages == [3]
    assert "page(s) 3" in (result.detail or "")


def test_quote_the_document_never_contains(db_session: Session, project: Project) -> None:
    paged = make_paged_document(db_session, project)

    result = verify_document_quote(
        db_session,
        document=paged.document,
        quote="Beacon LLC hired Jane Roe in 2020",
        page_number=3,
    )

    assert result.status == "mismatch"
    assert result.found_on_pages == []


def test_missing_page_and_chunk(db_session: Session, project: Project) -> None:
    paged = make_paged_document(db_session, project)
    verifier = DocumentQuoteVerifier(db_session, paged.document)

    page = verifier.verify(quote="Acme Corp", page_number=7)
    chunk = verifier.verify(quote="Acme Corp", chunk_index=9)

    assert page.status == "page_not_found"
    assert page.found_on_pages == [1, 2]
    assert chunk.status == "chunk_not_found"


def test_chunk_citation_checks_the_chunk_content(db_session: Session, project: Project) -> None:
    paged = make_paged_document(db_session, project)
    verifier = DocumentQuoteVerifier(db_session, paged.document)

    by_index = verifier.verify(quote="general counsel", chunk_index=1)
    by_id = verifier.verify(quote="general counsel", chunk_id=paged.chunks[1].id)
    wrong_chunk = verifier.verify(quote="general counsel", chunk_index=0)

    assert by_index.status == by_id.status == "verified"
    assert by_id.chunk_index == 1
    assert by_index.match is not None
    content = paged.chunks[1].content
    assert content[by_index.match["start_offset"] : by_index.match["end_offset"]] == (
        "general counsel"
    )
    assert wrong_chunk.status == "mismatch"
    assert wrong_chunk.found_on_pages == [2]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"quote": "   ", "page_number": 1}, "empty"),
        ({"quote": "x" * (MAX_QUOTE_CHARS + 1), "page_number": 1}, "maximum"),
        ({"quote": "Acme Corp"}, "needs page_number"),
    ],
)
def test_malformed_citations_are_refused(
    db_session: Session, project: Project, kwargs: dict, message: str
) -> None:
    paged = make_paged_document(db_session, project)
    with pytest.raises(CitationInputError, match=message):
        verify_document_quote(db_session, document=paged.document, **kwargs)


def test_other_page_search_stops_at_its_budget_and_says_so(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.modules.document_citations.verification as verification

    paged = make_paged_document(db_session, project)
    # Page 1 alone exhausts the budget, so page 3 is never read.
    monkeypatch.setattr(verification, "FOUND_ON_PAGES_CHAR_BUDGET", 10)

    result = verify_document_quote(
        db_session, document=paged.document, quote="Beacon LLC hired", page_number=2
    )

    assert result.status == "mismatch"
    assert result.found_on_pages == []
    assert result.search_truncated is True
    assert result.as_dict()["search_truncated"] is True


def test_batch_mode_skips_the_other_page_search(db_session: Session, project: Project) -> None:
    paged = make_paged_document(db_session, project)
    verifier = DocumentQuoteVerifier(db_session, paged.document)

    result = verifier.verify(quote="Beacon LLC hired", page_number=1, search_other_pages=False)

    assert result.status == "mismatch"
    assert result.found_on_pages == []
    assert result.search_truncated is False
    assert verifier.chars_loaded == len(PAGE_1)
