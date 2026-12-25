"""Check the quotes a model cited against the page text they came from.

Run: python examples/check_llm_citations.py
"""

from __future__ import annotations

from lodge_verbatim import QuoteSearcher

# Text as a PDF parser hands it over: curly quotes, a ligature, an em dash,
# and words hyphenated across line breaks.
PAGE = (
    "Revenue for the quarter was $4.2 million, up 18% year over year. The\n"
    "board described the result as “the strongest since the com-\n"
    "pany’s founding” — driven by the ofﬁce-\nfurniture line."
)

# What a model claimed the page says.
CITED = [
    "Revenue for the quarter was $4.2 million, up 18% year over year.",
    'described the result as "the strongest since the company\'s founding"',
    "driven by the office-furniture line",
    "Revenue for the quarter was $4.8 million",  # a changed number
    "Revenue for the quarter was $4",  # a number cut short
    "the best quarter since the company's founding",  # a paraphrase
]


def main() -> None:
    searcher = QuoteSearcher(PAGE)  # normalises the page once for every quote
    for quote in CITED:
        match = searcher.find(quote)
        if match is None:
            print(f"NOT FOUND  {quote!r}")
        else:
            span = PAGE[match.start : match.end].replace("\n", "\\n")
            print(f"verified   {quote!r}\n           source[{match.start}:{match.end}] = {span!r}")


if __name__ == "__main__":
    main()
