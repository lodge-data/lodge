"""Publishing module — citation metadata + citation string formatters.

Exposes citation metadata read/write helpers and string
generators for APA, BibTeX, RIS, and Chicago. DOI minting, the
report builder, and additional export format converters live in
sibling modules.
"""

from backend.modules.publishing.citation import (
    CitationMetadataError,
    get_citation_metadata,
    set_citation_metadata,
)
from backend.modules.publishing.formats import (
    FormatContext,
    format_apa,
    format_bibtex,
    format_chicago,
    format_ris,
)

__all__ = [
    "CitationMetadataError",
    "FormatContext",
    "format_apa",
    "format_bibtex",
    "format_chicago",
    "format_ris",
    "get_citation_metadata",
    "set_citation_metadata",
]
