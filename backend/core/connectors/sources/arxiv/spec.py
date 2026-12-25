"""Config spec for the arXiv source."""

from __future__ import annotations

from backend.core.connectors.sources.spec import FILE_INGEST_CATEGORY_SCHEMA, ConfigSpec


def build_arxiv_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="arXiv",
        documentation_url="https://info.arxiv.org/help/api/user-manual.html",
        config_schema={
            "type": "object",
            "required": ["query", "max_results"],
            "properties": {
                "query": {
                    "type": "string",
                    "title": "Search query",
                    "description": (
                        "arXiv search terms. The connector searches the title, "
                        "abstract, author, and metadata fields."
                    ),
                    "default": "large language models",
                    "minLength": 1,
                    "maxLength": 256,
                },
                "category": {
                    "type": "string",
                    "title": "Category",
                    "description": "Optional arXiv category such as cs.CL, cs.AI, stat.ML.",
                    "default": "cs.CL",
                    "maxLength": 32,
                },
                "from_year": {
                    "type": "integer",
                    "title": "From year",
                    "default": 2020,
                    "minimum": 1991,
                    "maximum": 2100,
                },
                "to_year": {
                    "type": "integer",
                    "title": "To year",
                    "default": 2026,
                    "minimum": 1991,
                    "maximum": 2100,
                },
                "max_results": {
                    "type": "integer",
                    "title": "Maximum papers",
                    "description": "Bounded number of PDFs to ingest in one sync run.",
                    "default": 25,
                    "minimum": 1,
                    "maximum": 200,
                },
                "sort_by": {
                    "type": "string",
                    "title": "Sort by",
                    "default": "submittedDate",
                    "enum": ["relevance", "lastUpdatedDate", "submittedDate"],
                },
                "sort_order": {
                    "type": "string",
                    "title": "Sort order",
                    "default": "descending",
                    "enum": ["ascending", "descending"],
                },
                "mailto": {
                    "type": "string",
                    "title": "Contact email",
                    "description": "Optional contact email included in the User-Agent.",
                    "default": "",
                    "format": "email",
                    "maxLength": 256,
                },
                "estimated_pdf_bytes": {
                    "type": "integer",
                    "title": "Estimated PDF bytes",
                    "description": (
                        "Preview-only size estimate per paper; sync downloads real PDFs."
                    ),
                    "default": 1500000,
                    "minimum": 1,
                    "maximum": 50000000,
                },
                "ingest": {
                    **FILE_INGEST_CATEGORY_SCHEMA,
                    "description": (
                        "arXiv emits PDF documents. Keep documents=extract to ingest "
                        "full paper text; other categories are unused."
                    ),
                },
            },
        },
        credentials_schema={"type": "object", "properties": {}},
        supports_oauth=False,
    )
