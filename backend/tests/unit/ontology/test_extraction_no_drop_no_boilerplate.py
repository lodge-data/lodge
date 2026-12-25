from __future__ import annotations

from backend.modules.ontology.foundry.records_prompts import (
    format_extraction_user_message,
    strip_release_boilerplate,
)
from backend.modules.ontology.foundry.records_schema import EntityRecord


def test_a_single_cue_as_a_string_does_not_lose_the_record() -> None:
    """Every dropped record in the audit failed here and nowhere else.

    The model wrote a bare string where the schema declares a list, the record
    was discarded, and the relations pointing at it were discarded after it.
    Brackets are not worth an entity.
    """

    record = EntityRecord.model_validate(
        {
            "record_id": "r1",
            "canonical_name": "C. C. Vandrell",
            "entity_type": "person",
            "salient_context": "STOCKHOLM 9024",
        }
    )
    assert record.salient_context == ["STOCKHOLM 9024"]

    already_a_list = EntityRecord.model_validate(
        {
            "record_id": "r2",
            "canonical_name": "Vandrell",
            "entity_type": "person",
            "salient_context": ["A", "B"],
        }
    )
    assert already_a_list.salient_context == ["A", "B"]

    empty = EntityRecord.model_validate(
        {
            "record_id": "r3",
            "canonical_name": "RYBAT",
            "entity_type": "world_object",
            "salient_context": "   ",
        }
    )
    assert empty.salient_context == []


def test_the_release_stamp_is_stripped_before_the_model_reads_it() -> None:
    """The stamp names a president on documents that are about someone else."""

    body = (
        "104-10077-10382\n"
        "2025 RELEASE UNDER THE PRESIDENT JOHN F. KENNEDY ASSASSINATION "
        "RECORDS ACT OF 1992\n"
        "TO: WAVE\nFROM: DIRECTOR\n"
    )
    stripped = strip_release_boilerplate(body)
    assert "KENNEDY" not in stripped.upper()
    # Everything that is actually the document survives.
    assert "104-10077-10382" in stripped
    assert "TO: WAVE" in stripped
    assert "FROM: DIRECTOR" in stripped


def test_a_document_naming_a_president_in_its_body_keeps_the_name() -> None:
    """Only the stamp goes. A cable genuinely about a president still says so."""

    body = (
        "2025 RELEASE UNDER THE PRESIDENT JOHN F. KENNEDY ASSASSINATION "
        "RECORDS ACT OF 1992\n"
        "PRESIDENT KENDRICK MET WITH THE DIRECTOR ON 10 DEC 1963.\n"
    )
    stripped = strip_release_boilerplate(body)
    assert "PRESIDENT KENDRICK MET WITH THE DIRECTOR" in stripped
    assert "RECORDS ACT" not in stripped.upper()


def test_the_document_id_never_reaches_the_model_as_content() -> None:
    """It was being extracted as an entity in its own right."""

    message = format_extraction_user_message(
        "aaaaaaaa-0000-4000-8000-000000000006",
        "TO: WAVE\nFROM: DIRECTOR\n",
        source_header="title: 104-10112-10148.pdf\n",
    )
    assert "aaaaaaaa-0000-4000-8000-000000000006" not in message
    assert "Document id" not in message
    # The source header still anchors the extraction.
    assert "104-10112-10148.pdf" in message
    assert "TO: WAVE" in message
