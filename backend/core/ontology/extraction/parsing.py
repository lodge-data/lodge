"""
LLM response parsing: extract JSON from messy output.

Used by extract.py, resolve.py, and agent.py to handle LLM responses
that may contain <think> tags, markdown fences, or other wrapper text.
"""

import re

from backend.core.llm.text import strip_think_tags


def extract_json_text(raw: str) -> str:
    """Extract clean JSON text from an LLM response.

    Handles: <think> tags, ```json fences, bare ``` fences,
    and responses where JSON is buried inside think blocks.
    """
    text = strip_think_tags(raw)

    # If nothing outside think tags, try to find JSON inside the raw response
    if not text or text == "{}":
        json_match = re.search(r"\{[\s\S]*\}", raw)
        if json_match:
            text = json_match.group(0)

    # Strip markdown code fences
    if "```json" in text:
        text = text.split("```json", 1)[1]
    if "```" in text:
        text = text[: text.rfind("```")]
    elif text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text[3:]

    return text.strip()
