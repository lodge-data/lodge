from backend.core.ontology.table_prose_filter import (
    filter_table_like_chunks,
    is_table_like_prose,
)


def test_detects_table_like_poll_text_when_source_is_table_shaped() -> None:
    assert is_table_like_prose(
        "1. St. Francis (8-3) vs King 2. Prairie Ridge (10-1) "
        "3. Providence Catholic (8-3) vs Washington 4. Cary Grove (9-2) "
        "@ Belvidere North",
        source_title="Week 12 Class 5A Top 10 poll",
    )


def test_does_not_treat_normal_prose_with_one_score_as_table() -> None:
    assert not is_table_like_prose(
        "Quarterback Fernando Mendoza played well after transferring. "
        "The article mentions one 31-14 score but otherwise reads as prose.",
        source_title="National Championship preview",
    )


def test_chunk_filter_requires_table_backed_source() -> None:
    chunks = [
        {
            "content": (
                "1. St. Francis (8-3) vs King 2. Prairie Ridge (10-1) "
                "3. Providence Catholic (8-3) vs Washington"
            ),
            "metadata_json": {},
        }
    ]

    kept_without_table, skipped_without_table = filter_table_like_chunks(
        chunks,
        table_backed_source=False,
        source_title="Week 12 Class 5A Top 10 poll",
    )
    kept_with_table, skipped_with_table = filter_table_like_chunks(
        chunks,
        table_backed_source=True,
        source_title="Week 12 Class 5A Top 10 poll",
    )

    assert len(kept_without_table) == 1
    assert skipped_without_table == []
    assert kept_with_table == []
    assert len(skipped_with_table) == 1

