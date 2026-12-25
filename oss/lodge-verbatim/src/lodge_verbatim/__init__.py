"""Verify that a quotation appears verbatim in its source, with exact offsets.

Built for checking the quotes a language model cites against the document it
cites them from: tolerant of the differences a faithful copy picks up from a
parsed PDF or web page (curly quotes, ligatures, dashes, line-break
hyphenation, whitespace), strict about everything else (case, digits, words,
punctuation).
"""

from lodge_verbatim._match import (
    NormalizedText,
    PreparedQuote,
    QuoteMatch,
    QuoteSearcher,
    find_quote,
    normalize_quote_text,
    prepare_quote,
)

__version__ = "0.1.0"

__all__ = [
    "NormalizedText",
    "PreparedQuote",
    "QuoteMatch",
    "QuoteSearcher",
    "find_quote",
    "normalize_quote_text",
    "prepare_quote",
]
