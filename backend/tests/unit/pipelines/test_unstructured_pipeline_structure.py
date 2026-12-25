"""Structured element shape tests for the Unstructured ingestion pipeline."""

from __future__ import annotations

import pytest

from backend.core.ingestion.unstructured_pipeline import partition_document
from backend.tests.unit.pipelines.unstructured_pipeline_helpers import Element, Metadata

pytestmark = pytest.mark.unit


class TestStructuredElementShape:
    def test_partition_document_preserves_mixed_element_metadata(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        title = Element(
            element_id="title-1",
            category="Title",
            text="Methods",
            category_depth=0,
            page_number="1",
        )
        paragraph = Element(
            element_id="para-1",
            category="NarrativeText",
            text="Participants described project workflows and review checkpoints.",
            parent_id="title-1",
            page_number=1,
        )
        list_item = Element(
            element_id="list-1",
            category="ListItem",
            text="First coding pass captured role, organization, and risk signals.",
            parent_element_id="title-1",
            page_number=1,
        )
        table = Element(
            element_id="table-1",
            category="Table",
            text="Team Count\nResearch 12\nOperations 7",
            text_as_html=(
                '<table onclick="steal()"><tr><th scope="col">Team</th>'
                '<th style="color:red">Count</th></tr><tr><td colspan="2">'
                "Research<script>alert(1)</script></td></tr></table>"
            ),
            page_number=2,
            coordinates={"points": [(0, 0), (1, 1)]},
        )
        raw_elements = [title, paragraph, list_item, table]

        class _ChunkElement:
            text = "\n".join(element.text for element in raw_elements)
            metadata = Metadata(orig_elements=raw_elements, page_number=2, source_format="fake")

        def _fake_partition(file, content_type, metadata_filename):  # noqa: ANN001
            return raw_elements

        def _fake_chunk_by_title(elements, **kwargs):  # noqa: ANN001, ANN003
            assert kwargs["include_orig_elements"] is True
            assert elements == raw_elements
            return [_ChunkElement()]

        import unstructured.chunking.title as title_mod  # type: ignore[import-not-found]
        import unstructured.partition.auto as auto_mod  # type: ignore[import-not-found]

        monkeypatch.setattr(auto_mod, "partition", _fake_partition)
        monkeypatch.setattr(title_mod, "chunk_by_title", _fake_chunk_by_title)

        result = partition_document(
            b"fake mixed document bytes",
            "application/pdf",
            "../provider/path/report.pdf",
        )

        assert result is not None
        assert [element.element_type for element in result.elements] == [
            "Title",
            "NarrativeText",
            "ListItem",
            "Table",
        ]
        assert result.elements[0].section_path == ["Methods"]
        assert result.elements[1].parent_element_id == "title-1"
        assert result.elements[1].section_path == ["Methods"]
        assert result.elements[2].parent_element_id == "title-1"
        assert result.elements[3].text_as_html == (
            '<table><tr><th scope="col">Team</th><th>Count</th></tr>'
            '<tr><td colspan="2">Research</td></tr></table>'
        )
        assert result.elements[3].metadata_json["coordinates"] == {"points": [[0, 0], [1, 1]]}
        assert "text_as_html" not in result.elements[3].metadata_json

        chunk_metadata = result.chunks[0].metadata_json
        assert chunk_metadata["mapping_status"] == "mapped"
        assert chunk_metadata["element_ids"] == ["title-1", "para-1", "list-1", "table-1"]
        assert chunk_metadata["element_indexes"] == [0, 1, 2, 3]
        assert chunk_metadata["element_types"] == ["Title", "NarrativeText", "ListItem", "Table"]
        assert chunk_metadata["section_path"] == ["Methods"]
        assert chunk_metadata["page_numbers"] == [1, 2]
        assert chunk_metadata["unstructured_metadata"] == {
            "page_number": 2,
            "source_format": "fake",
        }

        structure = result.metadata_json["structure_summary"]
        assert structure["element_type_counts"] == {
            "Title": 1,
            "NarrativeText": 1,
            "ListItem": 1,
            "Table": 1,
        }
        assert structure["table_count"] == 1
        assert structure["pages"] == [1, 2]
        assert structure["outline"] == [
            {
                "element_index": 0,
                "title": "Methods",
                "section_path": ["Methods"],
                "page_number": 1,
            }
        ]
