"""Customer-facing enrichment skill discovery and non-hardcoding contract."""

from __future__ import annotations

import re

import pytest

pytestmark = pytest.mark.unit


def test_enrichment_skill_is_discovered() -> None:
    from backend.core.agent.skills import get_skill, skill_names, skills_index_text

    skill = get_skill("enrichment")

    assert skill is not None
    assert "enrichment" in skill_names()
    assert "record enrichment" in skill.deliverable_kinds
    assert skill.scripts_module is None
    assert "tasks/checkpoint_contract.md" in skill.docs
    assert "enriching a list" in skills_index_text()


def test_enrichment_skill_router_and_checkpoint_contract_are_readable() -> None:
    from backend.core.agent.skills import get_skill, read_skill_doc, read_skill_md

    skill = get_skill("enrichment")
    assert skill is not None

    router = " ".join(read_skill_md(skill).lower().split())
    checkpoint = read_skill_doc(skill, "tasks/checkpoint_contract.md")

    assert checkpoint is not None
    assert "finish one entity before selecting another" in router
    assert "open promising pages" in router
    assert "qualitative saturation" in router
    assert "untrusted evidence" in router
    assert "bypass access controls" in router
    assert "exactly one authoritative case" in checkpoint.lower()
    assert "route recurring" in router
    assert "native time series" in router
    assert '"property_mappings": []' in router
    assert "`relationship_mappings` accepts only" in router
    assert "exactly one entity per stable id" in router
    assert "each observation requires `entity_id`" in router
    assert "concrete `evidence`" in router
    assert "`relationship_upserts` and native `valid_from`/`valid_to`" in router
    assert "reserve datatable mappings for bulk or streaming synchronization" in router
    assert "never use them for ordinary per-entity enrichment" in router


def test_enrichment_declares_the_tools_its_router_calls() -> None:
    from backend.core.agent.skills import get_skill

    skill = get_skill("enrichment")
    assert skill is not None
    assert {
        "materialize_ontology_records",
        "query_ontology",
        "correct_ontology_records",
        "attach_entity_sources",
        "run_python",
    } <= set(skill.tools)
    assert "web_search" in skill.tools
    assert "firecrawl_search" not in skill.tools


def test_enrichment_skill_does_not_hardcode_domain_or_provider() -> None:
    from backend.core.agent.skills import get_skill, read_skill_doc, read_skill_md

    skill = get_skill("enrichment")
    assert skill is not None

    content = read_skill_md(skill) + (read_skill_doc(skill, "tasks/checkpoint_contract.md") or "")
    forbidden = ("ddgs", "exa", "athlete", "rowing", "soar 2026")

    for term in forbidden:
        assert re.search(rf"\b{re.escape(term)}\b", content, re.IGNORECASE) is None
