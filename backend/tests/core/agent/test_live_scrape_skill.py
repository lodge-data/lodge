"""Live-scrape skill discovery and the rails its parser contract must keep.

The contract assertions here are not style checks. Each one corresponds to a
sandbox or policy rule that silently rejects (or silently empties) a generated
extraction operation, verified against the real operation runtime.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.unit


def test_live_scrape_skill_is_discovered() -> None:
    from backend.core.agent.skills import get_skill, skill_names, skills_index_text

    skill = get_skill("live_scrape")

    assert skill is not None
    assert "live_scrape" in skill_names()
    assert "live scrape" in skill.deliverable_kinds
    assert "scheduled scrape" in skill.deliverable_kinds
    assert "social feed refresh" in skill.deliverable_kinds
    assert "x feed refresh" in skill.deliverable_kinds
    assert skill.scripts_module is None
    assert "tasks/parser_contract.md" in skill.docs
    assert "keeping an ontology live" in skills_index_text()


def test_router_makes_deterministic_extraction_the_default() -> None:
    """Discovery must be proven once, then encoded as a bounded pipeline."""
    from backend.core.agent.skills import get_skill, read_skill_md

    skill = get_skill("live_scrape")
    assert skill is not None
    router = " ".join(read_skill_md(skill).lower().split())
    assert "prove each source family before automation" in router
    assert "one current page" in router
    assert "one historical page" in router
    assert "cartesian target/year expansion" in router
    assert "registry-driven pipeline" in router
    assert "own source discovery" in router
    assert "bounded model extraction step" in router
    assert "deterministic operation" in router
    assert "refuses empty" in router
    assert "run the parser twice" in router
    assert "never rediscovers source mechanics" in router


def test_router_reads_generated_capability_schemas_without_help() -> None:
    from backend.core.agent.skills import get_skill, read_skill_md

    skill = get_skill("live_scrape")
    assert skill is not None
    router = read_skill_md(skill).lower()

    assert ".lodge/capabilities.json" in router
    assert ".lodge/capabilities/<capability-name>.json" in router
    assert "schema under `parameters`" in router
    assert "do not call" in router
    assert "`lodge help`" in router
    assert "schema changes, the generated file wins" in router
    assert router.index("read real capability schemas") < 1_500


def test_live_scrape_declares_the_tools_its_router_calls() -> None:
    from backend.core.agent.skills import get_skill

    skill = get_skill("live_scrape")
    assert skill is not None
    assert {
        "control_workflow_automation",
        "control_transform_workspace",
        "control_ontology_workspace",
        "query_project_sql",
        "query_ontology",
        "firecrawl_extract",
        "firecrawl_scrape",
    } <= set(skill.tools)


def test_load_skill_schema_explains_when_live_scrape_applies() -> None:
    from backend.core.agent.skills.tool import LoadSkillTool

    description = LoadSkillTool().schema()["description"].lower()

    assert "live_scrape" in description
    assert "discovering source families and historical traversal rules" in description


def test_parser_contract_names_the_rules_that_actually_reject_source() -> None:
    from backend.core.agent.skills import get_skill, read_skill_doc

    skill = get_skill("live_scrape")
    assert skill is not None
    contract = read_skill_doc(skill, "tasks/parser_contract.md")
    assert contract is not None
    lowered = contract.lower()

    # Each of these is a rule that rejects the source at authoring time, or
    # silently empties the ontology at run time. Verified against the real
    # operation policy and sandbox.
    assert "pandas.read_html" in lowered  # blocked by the transform-only AST policy
    assert "lxml" in lowered  # approved import root, no package_requirements
    assert "beautifulsoup4" in lowered  # requestable: needs operator approval
    assert "requestable package" in lowered
    assert "docstring" in lowered  # URL literals rejected, comments included
    assert "list of input asset dicts" in lowered  # inputs is a list, not a mapping
    assert "source line" in lowered  # str(exc) is suppressed; only the line shows
    assert "upsert key" in lowered  # idempotent re-runs


def test_parser_contract_does_not_hardcode_a_domain() -> None:
    """The skill is a procedure, not a subject. It must not bake in one source."""
    import re

    from backend.core.agent.skills import get_skill, read_skill_doc, read_skill_md

    skill = get_skill("live_scrape")
    assert skill is not None
    content = read_skill_md(skill) + (read_skill_doc(skill, "tasks/parser_contract.md") or "")

    for term in ("wctc", "wisconsin", "graduation-program", "cascadia"):
        assert re.search(rf"\b{re.escape(term)}\b", content, re.IGNORECASE) is None


def test_skill_docs_ship_no_copyable_example_url() -> None:
    """The contract bans URL literals in function source, so the docs must not
    hand an agent one to copy.

    The scheme tokens themselves have to appear -- the doc names the prefixes it
    is banning. What must not appear is a scheme followed by an actual host,
    which is what would get pasted into a docstring and refuse the function.
    """
    import re

    from backend.core.agent.skills import get_skill, read_skill_doc, read_skill_md

    skill = get_skill("live_scrape")
    assert skill is not None
    content = read_skill_md(skill) + (read_skill_doc(skill, "tasks/parser_contract.md") or "")

    assert re.search(r"(https?|ftp|s3)://[A-Za-z0-9]", content) is None


def test_live_scrape_skill_routes_public_x_through_validated_rss() -> None:
    from backend.core.agent.skills import get_skill, read_skill_md

    skill = get_skill("live_scrape")
    assert skill is not None
    content = read_skill_md(skill).lower()

    assert "rss/atom connector" in content
    assert "fxtwitter.com/{handle}/feed.xml" in content
    assert "not firecrawl" in content
    assert "http 200 and well-formed xml alone" in content
    assert "provider-error" in content
    assert "whitelist, login, or" in content
    assert "empty-feed sentinel" in content
    assert "(feed_url, entry_id)" in content
    assert "complete x archive" in content
