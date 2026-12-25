"""Unit tests for the NSF DMP renderer.

The renderer is a pure function of an :class:`NsfDmpContext`, so
these tests build contexts directly without seeding DB rows. The
gather-from-DB path is exercised in the API integration tests.
"""

from __future__ import annotations

from datetime import date

import pytest

from backend.models.projects.projects import IrbMetadata
from backend.modules.dmp.context import TODO_MARK, DmpContext, DmpPublication
from backend.modules.dmp.nsf import render_nsf_dmp_markdown

# Aliases kept so this test file reads the same as when the NSF
# renderer owned its own types. The shared types live in
# context.py now; aliasing here documents the rename inline.
NsfDmpContext = DmpContext
NsfDmpPublication = DmpPublication

pytestmark = pytest.mark.unit


def _ctx(**overrides) -> NsfDmpContext:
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
    return NsfDmpContext(**base)


class TestSectionStructure:
    def test_renders_all_five_sections(self) -> None:
        out = render_nsf_dmp_markdown(_ctx())
        # PAPPG II.C.2.j numbered sections must each be present.
        for header in (
            "## 1. Types of Data Produced",
            "## 2. Data and Metadata Standards",
            "## 3. Policies for Access and Sharing",
            "## 4. Policies for Re-use, Re-distribution, and Derivatives",
            "## 5. Plans for Archiving and Preservation",
        ):
            assert header in out

    def test_includes_title_and_generated_date(self) -> None:
        out = render_nsf_dmp_markdown(_ctx(project_name="Q1 Study"))
        assert "# Data Management Plan — Q1 Study" in out
        assert "2026-04-19" in out

    def test_deterministic_output(self) -> None:
        # Same input → byte-for-byte same output. Important for
        # diff-review when an operator regenerates after edits.
        out1 = render_nsf_dmp_markdown(_ctx(project_name="X"))
        out2 = render_nsf_dmp_markdown(_ctx(project_name="X"))
        assert out1 == out2

    def test_trailing_search_for_todo_instruction(self) -> None:
        # Final paragraph must remind the PI to scan for TODOs so a
        # half-blank draft can't accidentally ship.
        out = render_nsf_dmp_markdown(_ctx())
        assert "Search this document for `[TODO" in out


class TestProjectSummary:
    def test_uses_description_when_present(self) -> None:
        out = render_nsf_dmp_markdown(_ctx(project_description="Studies the migration of birds."))
        assert "Studies the migration of birds." in out

    def test_todo_when_description_missing(self) -> None:
        out = render_nsf_dmp_markdown(_ctx(project_description=None))
        assert f"{TODO_MARK}Provide a one-paragraph project summary." in out

    def test_owner_renders_as_pi(self) -> None:
        out = render_nsf_dmp_markdown(_ctx(project_owner_name="Dr. Jane Doe"))
        assert "**Principal Investigator:** Dr. Jane Doe" in out


class TestSection1AssetCounts:
    def test_lists_counts_alphabetical(self) -> None:
        out = render_nsf_dmp_markdown(
            _ctx(asset_counts={"Documents": 12, "Data tables": 4, "Entities": 80})
        )
        # Sorted alphabetically by display label.
        body = out.split("## 1. Types of Data Produced")[1]
        idx_data = body.index("Data tables")
        idx_doc = body.index("Documents")
        idx_ent = body.index("Entities")
        assert idx_data < idx_doc < idx_ent
        assert "**Data tables** — 4" in body
        assert "**Documents** — 12" in body
        assert "**Entities** — 80" in body

    def test_todo_when_no_assets(self) -> None:
        out = render_nsf_dmp_markdown(_ctx(asset_counts={}))
        body = out.split("## 1. Types of Data Produced")[1]
        assert TODO_MARK in body


class TestSection3Irb:
    def test_full_irb_renders_clean(self) -> None:
        irb = IrbMetadata(
            protocol_number="IRB-2026-001",
            review_type="Expedited",
            institution="Univ of Example",
            principal_investigator="Jane Doe",
            approval_date=date(2026, 1, 1),
            expiration_date=date(2027, 1, 1),
            consent_basis="InformedConsent",
        )
        out = render_nsf_dmp_markdown(_ctx(irb=irb))
        section = out.split("## 3.")[1].split("## 4.")[0]
        assert "**IRB-2026-001**" in section
        assert "(Expedited)" in section
        assert "Univ of Example" in section
        assert "InformedConsent" in section
        assert "**2027-01-01**" in section
        # Should NOT have the "describe whether the project involves
        # human subjects" placeholder when IRB is fully populated.
        assert "Describe whether the project involves human subjects" not in section

    def test_todo_when_irb_missing(self) -> None:
        out = render_nsf_dmp_markdown(_ctx(irb=None))
        section = out.split("## 3.")[1].split("## 4.")[0]
        assert "Describe whether the project involves human subjects" in section

    def test_partial_irb_flags_completion_required(self) -> None:
        # IrbMetadata exists but no protocol_number -> the renderer
        # should surface a TODO instead of pretending it's complete.
        irb = IrbMetadata(approval_date=date(2026, 1, 1))
        out = render_nsf_dmp_markdown(_ctx(irb=irb))
        section = out.split("## 3.")[1].split("## 4.")[0]
        assert "partially populated" in section


class TestSection4Publications:
    def test_renders_publication_metadata(self) -> None:
        pubs = (
            NsfDmpPublication(
                label="Q1 Bird Migration",
                description="Spring 2026 cohort.",
                doi="10.1234/q1bird",
                license="CC-BY-4.0",
                publisher="Lodge",
                publication_year=2026,
            ),
        )
        out = render_nsf_dmp_markdown(_ctx(publications=pubs))
        section = out.split("## 4.")[1].split("## 5.")[0]
        assert "**Q1 Bird Migration**" in section
        assert "(2026)" in section
        assert "DOI: `10.1234/q1bird`" in section
        assert "License: CC-BY-4.0" in section
        assert "Publisher: Lodge" in section
        assert "Spring 2026 cohort." in section

    def test_no_publications_renders_placeholder_paragraph(self) -> None:
        out = render_nsf_dmp_markdown(_ctx(publications=()))
        section = out.split("## 4.")[1].split("## 5.")[0]
        assert "No datasets have been published yet." in section

    def test_handles_partial_citation_metadata(self) -> None:
        # DOI + publisher only — no license, no year.
        pubs = (
            NsfDmpPublication(
                label="Working Notes",
                description=None,
                doi="10.1234/notes",
                license=None,
                publisher=None,
                publication_year=None,
            ),
        )
        out = render_nsf_dmp_markdown(_ctx(publications=pubs))
        section = out.split("## 4.")[1].split("## 5.")[0]
        assert "**Working Notes**" in section
        assert "DOI: `10.1234/notes`" in section
        # No empty "License: None" or "(None)" leaks.
        assert "License: None" not in section
        assert "(None)" not in section
