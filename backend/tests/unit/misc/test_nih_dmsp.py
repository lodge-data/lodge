"""Unit tests for the NIH DMSP renderer.

Pure function of a :class:`DmpContext`; tests build contexts directly.
"""

from __future__ import annotations

from datetime import date

import pytest

from backend.models.projects.projects import IrbMetadata
from backend.modules.dmp.context import TODO_MARK, DmpContext, DmpPublication
from backend.modules.dmp.nih import render_nih_dmsp_markdown

pytestmark = pytest.mark.unit


def _ctx(**overrides) -> DmpContext:
    base = dict(
        project_name="Sample Project",
        project_description=None,
        project_owner_name=None,
        generated_on=date(2026, 4, 19),
        asset_counts={},
        irb=None,
        publications=(),
    )
    base.update(overrides)
    return DmpContext(**base)


class TestSixElements:
    def test_all_six_elements_present(self) -> None:
        out = render_nih_dmsp_markdown(_ctx())
        for header in (
            "## Element 1: Data Type",
            "## Element 2: Related Tools, Software and/or Code",
            "## Element 3: Standards",
            "## Element 4: Data Preservation, Access, and Associated Timelines",
            "## Element 5: Access, Distribution, or Reuse Considerations",
            "## Element 6: Oversight of Data Management and Sharing",
        ):
            assert header in out

    def test_title_and_date_rendered(self) -> None:
        out = render_nih_dmsp_markdown(_ctx(project_name="Q1 Study"))
        assert "# Data Management and Sharing Plan — Q1 Study" in out
        assert "2026-04-19" in out

    def test_references_not_od_2021_013(self) -> None:
        # The trailer + preamble cite the NIH notice so reviewers know
        # which template this tracks.
        out = render_nih_dmsp_markdown(_ctx())
        assert "NOT-OD-21-013" in out

    def test_deterministic_output(self) -> None:
        out1 = render_nih_dmsp_markdown(_ctx(project_name="X"))
        out2 = render_nih_dmsp_markdown(_ctx(project_name="X"))
        assert out1 == out2

    def test_trailing_todo_scan_instruction(self) -> None:
        out = render_nih_dmsp_markdown(_ctx())
        assert "Search this document for `[TODO" in out


class TestElement1DataType:
    def test_enumerates_asset_counts_alphabetical(self) -> None:
        out = render_nih_dmsp_markdown(_ctx(asset_counts={"Documents": 5, "Data tables": 2}))
        section = out.split("## Element 1:")[1].split("## Element 2:")[0]
        assert "**Data tables** — 2" in section
        assert "**Documents** — 5" in section
        # Alphabetical — Data tables before Documents.
        assert section.index("Data tables") < section.index("Documents")

    def test_todo_when_no_assets(self) -> None:
        out = render_nih_dmsp_markdown(_ctx())
        section = out.split("## Element 1:")[1].split("## Element 2:")[0]
        assert TODO_MARK in section


class TestElement4Publications:
    def test_renders_publication_with_doi(self) -> None:
        pubs = (
            DmpPublication(
                label="Cohort A",
                description="2026 spring release.",
                doi="10.1234/cohortA",
                license="CC-BY-4.0",
                publisher="Lodge",
                publication_year=2026,
            ),
        )
        out = render_nih_dmsp_markdown(_ctx(publications=pubs))
        section = out.split("## Element 4:")[1].split("## Element 5:")[0]
        assert "**Cohort A**" in section
        assert "DOI: `10.1234/cohortA`" in section
        assert "2026 spring release." in section

    def test_no_publications_renders_standard_paragraph(self) -> None:
        # When there are no publications, Element 4 still renders
        # the platform-provided preservation paragraph — the PI
        # then fills in the repository-specific TODO.
        out = render_nih_dmsp_markdown(_ctx(publications=()))
        section = out.split("## Element 4:")[1].split("## Element 5:")[0]
        assert "Lodge PostgreSQL" in section
        assert TODO_MARK in section


class TestElement5AccessIrb:
    def test_full_irb_renders_clean(self) -> None:
        irb = IrbMetadata(
            protocol_number="IRB-2026-300",
            review_type="FullBoard",
            institution="NIH-Grantee U",
            approval_date=date(2026, 1, 1),
            expiration_date=date(2027, 1, 1),
            consent_basis="InformedConsent",
        )
        out = render_nih_dmsp_markdown(_ctx(irb=irb))
        section = out.split("## Element 5:")[1].split("## Element 6:")[0]
        assert "**IRB-2026-300**" in section
        assert "FullBoard" in section
        assert "NIH-Grantee U" in section
        # IRB rendered → the "Describe whether…" TODO should NOT fire.
        assert "Describe whether the project involves human" not in section

    def test_missing_irb_fires_todo(self) -> None:
        out = render_nih_dmsp_markdown(_ctx(irb=None))
        section = out.split("## Element 5:")[1].split("## Element 6:")[0]
        assert "Describe whether the project involves human" in section


class TestIrbNewlineSafety:
    def test_institution_newline_flattened(self) -> None:
        # An institution field with interior newlines (pasted from
        # letterhead) must not produce a hard break that corrupts
        # the DMSP markdown paragraph.
        irb = IrbMetadata(
            protocol_number="IRB-X",
            institution="Univ of\n Example\n(Downtown)",
            approval_date=date(2026, 1, 1),
            expiration_date=date(2027, 1, 1),
        )
        out = render_nih_dmsp_markdown(_ctx(irb=irb))
        # Collapsed to single-line — no leftover CR/LF inside the
        # IRB sentence.
        section = out.split("## Element 5:")[1].split("## Element 6:")[0]
        # The line containing the IRB sentence must be a single line,
        # i.e. no mid-sentence line break.
        irb_line = next(line for line in section.splitlines() if "IRB-X" in line)
        assert "Univ of Example (Downtown)" in irb_line


class TestProjectSummary:
    def test_uses_description_when_present(self) -> None:
        out = render_nih_dmsp_markdown(
            _ctx(project_description="Studies neuronal firing patterns.")
        )
        assert "## Project Context" in out
        assert "Studies neuronal firing patterns." in out

    def test_owner_renders_as_pi(self) -> None:
        out = render_nih_dmsp_markdown(
            _ctx(project_description="d", project_owner_name="Dr. Jane Doe")
        )
        assert "**Principal Investigator:** Dr. Jane Doe" in out

    def test_owner_without_description_still_renders_pi(self) -> None:
        # When description is absent but an owner exists, the PI
        # line still shows up (even without the "Project Context"
        # header) so the DMSP doesn't lose attribution.
        out = render_nih_dmsp_markdown(_ctx(project_owner_name="Dr. Solo"))
        assert "**Principal Investigator:** Dr. Solo" in out
        assert "## Project Context" not in out
