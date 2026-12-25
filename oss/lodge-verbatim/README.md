# lodge-verbatim

[![ci](https://github.com/lodge-data/lodge-verbatim/actions/workflows/ci.yml/badge.svg)](https://github.com/lodge-data/lodge-verbatim/actions/workflows/ci.yml)
[![license: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

Check that a quote appears verbatim in its source text, and get the exact
source offsets back.

Language models cite sources. Some of those quotes are real, some are
paraphrases, and some have a number quietly changed. Comparing them to the
source with `in` fails on nearly every real document, because the text a PDF
or HTML parser hands you differs from a faithful copy in ways that do not
matter: curly quotes, ligatures such as `ﬁ`, en and em dashes, non-breaking
spaces, soft hyphens, and words hyphenated across a line break
(`recog-\nnised`).

`lodge-verbatim` folds exactly those differences on both sides and nothing
else. Case, digits, words, word order and other punctuation must still match,
so a paraphrase or a changed figure is a miss, and a match has to start and
end on a word boundary, so `$4.2` is not found inside `$4.25`. Every normalized
character remembers where it came from, so a match maps back to the original
`[start, end)` span for highlighting or storage.

It is the citation check inside [Lodge](https://lodgelabs.ai), where every
fact an AI extracts from a document has to point at the line it came from.

Pure Python, no dependencies.

## Install

The package is not on PyPI yet. Install it from source:

```bash
pip install "git+https://github.com/lodge-data/lodge-verbatim.git"
```

From a clone of the Lodge repository, `pip install ./oss/lodge-verbatim` does the same.

## Use

```python
from lodge_verbatim import find_quote

page = "The board called it “the strongest since the com-\npany’s founding”."
match = find_quote(page, "the strongest since the company's founding")

assert match is not None
print(page[match.start : match.end])  # the original text, line break and all
print(match.hyphenation)  # joined

assert find_quote(page, "the strongest since the company's founding year") is None
```

Checking many quotes against one long page normalizes the page once:

```python
from lodge_verbatim import QuoteSearcher

page_text = "Revenue was $4.25 million, up 18% on a year ago."
cited_quotes = ["Revenue was $4.25 million", "up 18%", "Revenue was $4.2"]

searcher = QuoteSearcher(page_text)
for quote in cited_quotes:
    match = searcher.find(quote)
    print("verified " if match else "not found", quote)
```

That prints:

```
verified  Revenue was $4.25 million
verified  up 18%
not found Revenue was $4.2
```

`prepare_quote(quote)` does the quote side once, for searching the same quote
across many pages:

```python
from lodge_verbatim import QuoteSearcher, prepare_quote

prepared = prepare_quote("the strongest since the company's founding")
pages = ["An unrelated page.", "It was “the strongest since the company’s founding”."]
hits = [i for i, text in enumerate(pages) if QuoteSearcher(text).find(prepared)]
print(hits)  # [1]
```

See [`examples/check_llm_citations.py`](examples/check_llm_citations.py) for a
runnable script.

## What folds

1. Unicode compatibility folding (NFKC), applied to each letter together with
   the combining marks after it, so a decomposed accent (`e` followed by
   U+0301) matches a precomposed one (`é`). This also folds ligatures,
   full-width forms, the ellipsis character and exotic spaces. Superscripts,
   subscripts, circled numbers and vulgar fractions are not folded, because
   their plain reading is a different value: `5²` is not `52`, and `①` is
   not `1`.
2. Typographic quote marks to `'` and `"`, including primes, low quotes and
   guillemets.
3. Hyphen, non-breaking hyphen, figure dash, en dash, em dash, horizontal bar
   and minus sign to `-`.
4. Soft hyphens are removed.
5. A hyphen at a line break between two letters may be read joined
   (`recog-\nnised` as `recognised`) or kept (`well-\nknown` as
   `well-known`). Each one is decided on its own, so a quote can join one and
   keep another. `match.hyphenation` is `"kept"` when the match kept at least
   one, and `"joined"` otherwise.
6. Each whitespace run becomes one space, and the ends are trimmed.

Nothing else changes. Case, digits, words, word order and all other
punctuation must match.

A match must start and end on a word boundary. A quote that begins or ends
with a letter or digit is not found where the source carries the word or
number on (`$4.2` in `$4.25`, `2 million` in `4.2 million`, `cat` in
`concatenate`). Between two digits, `.`, `,`, `/`, `:` and `-` keep one number
going, so `2 million` is not found in `1/2 million` or `1-2 million`. A sign
before a number is part of it, so `4.2%` is not found in `-4.2%`. A quote that begins or ends with punctuation has no such
constraint on that side.

## API

| Name | What it does |
| --- | --- |
| `find_quote(source, quote)` | First verbatim occurrence on word boundaries, as `QuoteMatch(start, end, hyphenation)`, or `None`. `hyphenation` is `"joined"` or `"kept"`. |
| `QuoteSearcher(source).find(quote)` | The same, with the source normalized once for many quotes. |
| `prepare_quote(quote)` | A quote normalized once, reusable across sources. `.joined` and `.kept` are its two readings, useful as keys. |
| `normalize_quote_text(text, hyphenation="joined")` | `NormalizedText(text, source_index, source_end)`, with `source_span(start, end)` back to the original. `hyphenation` is `"joined"` or `"kept"`. |

An empty quote, after normalization, never matches.

## Develop

```bash
pip install -e '.[dev]'
pytest
```

See [CONTRIBUTING.md](CONTRIBUTING.md).

## From Lodge

`lodge-verbatim` is maintained by [Lodge](https://lodgelabs.ai), which
runs it in production. Lodge's other open-source pieces:

- [`lodge-egress`](https://github.com/lodge-data/lodge-egress): SSRF-safe outbound HTTP
- [`lodge-mutation-gate`](https://github.com/lodge-data/lodge-mutation-gate): fail a PR whose new guard lines no test covers
- [`lodge-linkage`](https://github.com/lodge-data/lodge-linkage): Fellegi-Sunter record linkage with an undecided band
- [`gpu-graph`](https://github.com/lodge-data/gpu-graph): million-node graphs in the browser,
  live in the [quantum exposure map](https://quantum.lodgelabs.ai)

## License

Apache-2.0
