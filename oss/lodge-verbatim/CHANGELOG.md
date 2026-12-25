# Changelog

All notable changes to lodge-verbatim are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [0.1.0] - Unreleased

First public release.

### Added

- `find_quote`, `QuoteSearcher` and `prepare_quote`: verbatim quote matching with exact source offsets.
- Folding of Unicode compatibility forms per base character and its combining marks (so NFC and NFD text match), typographic quotes, dashes, soft hyphens and whitespace.
- Line-break hyphens are read joined or kept one by one, so a quote may join one and keep another. `QuoteMatch.hyphenation` is `"joined"` or `"kept"`.
- Searching for a quote never backtracks through hyphen readings, and a quote that occurs nowhere costs one substring search over the source with its hyphens removed, so a crafted or very long quote cannot stall a search.
- Matches must start and end on word boundaries, so `$4.2` is not found in `$4.25`, `2 million` is not found in `1-2 million`, and `4.2%` is not found in `-4.2%`.
- Superscripts, subscripts, circled numbers and fractions are not folded to plain digits, so `5²` never matches `52`.
