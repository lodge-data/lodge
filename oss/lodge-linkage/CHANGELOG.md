# Changelog

## 0.1.0 (unreleased)

First public release.

- Fellegi-Sunter comparison levels: exact, token-set close, disagree, and
  missing (no evidence).
- u estimated from 5,000 seeded random pairs, with add-half smoothing.
- EM for m and lambda with u held fixed, and a posterior conditioned on
  blocking (`comparable_pairs`).
- Three outcomes (`match`, `non_match`, `undecided`) with a minimum uncertain
  band of 0.5, plus guards for required fields, distinct-on-mismatch fields,
  near misses (spelling variants and abbreviated forms) and pairs with no
  disagreement.
- `is_abbreviation`: one value is a shortened form of the other when each of
  its tokens equals, or is a prefix of at least `MIN_ABBREVIATION_PREFIX` (3)
  characters of, a distinct token of the other. `near_miss_comparison` counts
  it, so "Wofford" against "Wofford College" is undecided, not a non-match.
  `Decision.near_miss_field` names the field (it replaces
  `spelling_variant_field`).
- Blocking helpers: `block_on` and `candidate_pairs`, with `group_of` for
  two-source linkage and `max_block_size`.
- FEBRL4 benchmark against Splink in `benchmarks/`.
