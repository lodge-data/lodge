# lodge-linkage

[![ci](https://github.com/lodge-data/lodge-linkage/actions/workflows/ci.yml/badge.svg)](https://github.com/lodge-data/lodge-linkage/actions/workflows/ci.yml)
[![license: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

Fellegi-Sunter record linkage that knows when it does not know.

`lodge-linkage` finds records that describe the same real-world thing: the same
person in two rosters, the same supplier in two ERPs, the same part in two
catalogues. It is the probabilistic matcher inside [Lodge](https://lodgelabs.ai),
extracted so anyone can use it.

- **Three outcomes, not two.** Every pair is `match`, `non_match`, or
  `undecided`. Only the confident tails get a verdict. The uncertain middle is
  handed back to you, for a stronger model, a reviewer, or a rule you trust.
- **u comes from random pairs.** The disagreement probabilities are measured on
  the whole population, never on the blocked candidates, and the posterior
  accounts for what blocking already selected. Both details are explained
  below, because getting either wrong merges strangers.
- **Pure Python, no dependencies, Apache-2.0.** Nothing to compile and no GPL
  in the dependency tree.

## Install

The package is not on PyPI yet. Install it from source:

```bash
pip install "git+https://github.com/lodge-data/lodge-linkage.git"
```

From a clone of the Lodge repository, `pip install ./oss/lodge-linkage` does the same.

Python 3.10 or newer.

## Quickstart

Deduplicate one list. This example builds 400 synthetic people and plants 100
duplicates whose names are written surname first:

```python
import random

from lodge_linkage import Comparison, block_on, candidate_pairs, link

rng = random.Random(7)
first = ["Ada", "Ben", "Cleo", "Dev", "Eli", "Fay", "Gus", "Ines", "Joss", "Kit"]
last = ["Okafor", "Novak", "Silva", "Haddad", "Berg", "Rossi", "Patel", "Weber"]
cities = ["Springfield", "Riverton", "Fairview", "Lakeside", "Oakdale"]

records = {}
for i in range(400):
    person = {
        "name": f"{rng.choice(first)} {rng.choice(last)}",
        "city": rng.choice(cities),
        "dob": f"19{rng.randint(50, 99)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
    }
    records[f"p{i}"] = person
    if i % 4 == 0:
        given, family = person["name"].split()
        records[f"d{i}"] = {**person, "name": f"{family} {given}"}

comparisons = [
    Comparison("name", required=True),  # must agree for a match
    Comparison("city"),
    Comparison("dob", close_threshold=None),  # an identifier: exact or nothing
]

pairs = candidate_pairs(records, [block_on("dob"), block_on("name", prefix=3)])
result = link(records, pairs, comparisons)

print(len(pairs), "candidate pairs")
print(len(result.matches), "matches,", len(result.undecided), "undecided")
for decision in result.matches[:3]:
    print(decision.left, decision.right, f"{decision.probability:.4f}", decision.vector)
```

It prints:

```text
8654 candidate pairs
100 matches, 0 undecided
p0 d0 0.9991 (1, 0, 0)
p4 d4 0.9991 (1, 0, 0)
p8 d8 0.9991 (1, 0, 0)
```

Every planted duplicate is found, and the name level is `1` (`CLOSE`) because
token-set similarity reads "Novak Ada" and "Ada Novak" as the same name.

Pass every record you have, keyed by any hashable id. `result.undecided` is
your review queue. Every `Decision` carries the comparison vector, the
probability and the match weight in bits.

### Linking two sources

For linkage between two sources rather than deduplication within one, give
`candidate_pairs` a `group_of` so only cross-source pairs are formed, and tell
`link` how many cross-source pairs exist:

```python
from lodge_linkage import Comparison, block_on, candidate_pairs, link

firms = [
    f"{place} {trade}"
    for place in ("North", "Harbor", "Summit", "Cedar", "Granite", "Willow", "Copper", "Maple")
    for trade in ("Supply", "Freight", "Tooling", "Foods", "Textiles", "Metals", "Plastics")
]
crm = {
    f"crm{i}": {"name": firm, "postcode": f"AB{i % 12}", "phone": f"555-01{i:02d}"}
    for i, firm in enumerate(firms)
}
erp = {
    f"erp{i}": {"name": f"{firm.upper()} LTD", "postcode": f"AB{i % 12}", "phone": f"555-01{i:02d}"}
    for i, firm in enumerate(firms[:40])
}
records = {**crm, **erp}

pairs = candidate_pairs(
    records,
    [block_on("postcode")],
    group_of=lambda key: "crm" if key.startswith("crm") else "erp",
)
result = link(
    records,
    pairs,
    [
        Comparison("name", close_threshold=0.6, required=True),
        Comparison("postcode", close_threshold=None),
        Comparison("phone", close_threshold=None),
    ],
    comparable_pairs=len(crm) * len(erp),
)
print(len(pairs), "cross-source pairs")
print(len(result.matches), "matches,", len(result.non_matches), "non-matches")
print(len(result.undecided), "undecided")
```

It prints:

```text
188 cross-source pairs
40 matches, 148 non-matches
0 undecided
```

## How it decides

Each configured field lands on a level: `EXACT` (identical after normalising
case and whitespace), `CLOSE` (token-set similarity at or above
`close_threshold`, so "Smith Jane" and "Jane Smith" agree), `DISAGREE`, or
`MISSING` when either side is blank. A blank field carries no evidence either
way.

Expectation-maximisation fits `m`, the probability of each level among matches,
without labelled data. The posterior match probability of each pair is then
read against two thresholds, 0.99 and 0.01 by default. `Thresholds` refuses a
band narrower than 0.5, so the middle cannot be configured away by accident.

Four guards keep a confident-looking number from deciding a pair it should not:

| Guard | Effect |
| --- | --- |
| `required=True` | The field must be `EXACT` or `CLOSE` for a match, however high the probability. Different people on the same team can agree on everything except the name. |
| `distinct_on_mismatch=True` | A disagreement on this required field is a non-match even from the middle band. |
| Near misses | A `DISAGREE` that is a spelling variant ("Dorviger" and "Dorvinger") or an abbreviated form ("Illinois State Univ." and "Illinois State University", "Wofford" and "Wofford College") is never a non-match. Token similarity cannot tell either from a different name, so the pair stays undecided. An abbreviated form is a value whose every token equals, or is a 3+ character prefix of, a distinct token of the other value; "University of Georgia" and "Georgia Southern University" still disagree. |
| No disagreement | A pair where no field disagrees is never a non-match. A low probability there only means the shared values are common. |

Every decision carries its comparison vector, probability and match weight in
bits, so any verdict can be audited.

## Why u comes from random pairs

`u` is the probability of each level among pairs that are not matches. It
decides how much an agreement is worth: agreeing on a rare surname is strong
evidence, agreeing on "Smith" is weak, agreeing on a country code is nothing.

The tempting shortcut is to fit `u` by EM on the candidate pairs, alongside
`m`. That is the classic way to get Fellegi-Sunter catastrophically wrong.
Candidates survived blocking, so they are enriched for matches by construction.
On a tightly blocked corpus nearly every candidate agrees on every field. EM
sees one cluster, decides that agreement is simply what pairs look like, and
calls everything a match. Measured on an all-agreeing candidate set: the fitted
match share is 0.998 and every pair scores 0.998, including two different
people who share a name.

Random pairs are overwhelmingly non-matches, so they measure what agreement is
worth in this corpus. `lodge-linkage` samples 5,000 of them with a fixed seed
(the same input always gives the same verdicts) and holds `u` there while EM
fits only `m`. If everyone in the data shares a name, random pairs agree on it
as often as candidates do, its weight collapses to zero, and the pairs stay
undecided instead of merging.

Two further details make that estimate safe to use.

**A level the sample never saw is rare, not impossible.** In FEBRL4, date of
birth never agreed in 5,000 random pairs. Flooring that at a tiny constant
claims near-certainty that agreement means a match. Counts are add-half
smoothed instead, which puts an unseen level near 1 / (2n). That understates
rare agreement, so a borderline pair lands in the undecided middle rather than
in the match tail.

**The posterior must account for blocking.** EM runs on candidates, but `u` is
the population rate. A random non-match becomes a candidate only with
probability u(B), the share of non-match pairs blocking keeps, so among
candidates its vector has probability u(v) / u(B). Leaving u(B) out inflates
every pair's match odds by 1 / u(B), which is about nine bits on a typical
corpus. Blocking on date of birth then fills the candidates with strangers who
share a birthday, each looks impossible as a non-match, and EM drags them all
into the match class. `link` computes the correction from the number of
candidates and `comparable_pairs`.

Before both fixes, `lodge-linkage` called every one of FEBRL4's 185,046
candidate pairs a match. The tests in `tests/test_model.py` pin all three
failure modes so nobody simplifies them back in.

## Benchmark: FEBRL4 against Splink

[FEBRL4](https://recordlinkage.readthedocs.io/en/latest/ref-datasets.html) is a
standard synthetic linkage benchmark: two files of 5,000 person records, where
every record in the first has exactly one corrupted duplicate in the second.
Both libraries got the same records, the same four exact blocking rules (given
name, surname, date of birth, postcode, which yield 185,046 candidate pairs
containing 4,991 of the 5,000 true pairs), `u` from random pairs, and `m` from
unlabelled EM. Each used its own comparison functions. Splink, which has no
undecided outcome, is read at the same 0.99 and 0.01 thresholds.

| | lodge-linkage 0.1.0 | Splink 4.0.17 |
| --- | ---: | ---: |
| Matches called | 4,980 | 4,990 |
| Wrong matches | 0 | 0 |
| True matches rejected | 0 | 0 |
| Pairs left undecided | 208 (11 true matches) | 4 (1 true match) |
| Recall in the match tail | 0.996 | 0.998 |
| Wall time (one run) | 2.6 s | 3.5 s |

Neither library made a single error in either tail. Splink decides more of the
corpus, mostly because its Jaro-Winkler levels score typos as near-agreement,
where `lodge-linkage` treats a misspelt name as a disagreement it refuses to
reject on. The 208 undecided pairs are where `lodge-linkage` says "look at
these", and 197 of them are indeed not matches.

Choose Splink if you want a full-featured linkage workbench with SQL backends
and rich comparison libraries, and your organisation can take a GPL transitive
dependency (Splink 4 requires `python-igraph`). Choose `lodge-linkage` if you
want a small, dependency-free, permissively licensed scorer you can read in an
afternoon, embed in a product, and trust to hand back what it cannot decide.

Reproduce it from `benchmarks/` (the data ships inside the `recordlinkage`
package, so nothing is downloaded at run time):

```bash
uv run --no-project --python 3.12 --with "splink>=4,<5" --with recordlinkage --with .. \
    python febrl4.py --out results.json
```

The run above is recorded in `benchmarks/febrl4_results.json` (Python 3.12,
x86_64 Linux). Wall times are from that single run and vary by a second
either way between runs, so read them as "both take a few seconds".

## API

| Name | Purpose |
| --- | --- |
| `Comparison(field, close_threshold=0.9, required=False, split_on_punctuation=False, distinct_on_mismatch=False)` | One field's contribution to the comparison vector. |
| `block_on(*fields, prefix=None)` | A blocking rule grouping records that agree on every field. Any callable from a record to its keys is also a rule. |
| `candidate_pairs(records, rules, group_of=None, max_block_size=None)` | The union of every rule's pairs, each once, in a deterministic order. Raises `BlockTooLargeError` instead of silently skipping an oversized block. |
| `link(records, pairs, comparisons, thresholds=None, comparable_pairs=None)` | Fit the model and decide every pair. Returns a `LinkResult` with `matches`, `non_matches`, `undecided`, and the fitted `FSModel`. |
| `Thresholds(match=0.99, non_match=0.01)` | The two tails. |
| `estimate_u_from_random_pairs`, `fit_em`, `match_probability` | The statistics, for callers who want to assemble their own pipeline. |

## Limitations

- **Levels are coarse.** A field is exact, close by token-set overlap, or
  different. There are no Jaro-Winkler, numeric-distance or date-distance
  levels, so a typo reads as a disagreement and the pair is left undecided
  rather than matched.
- **Fields are treated as independent**, as in every Fellegi-Sunter model.
  Strongly correlated fields (city and postcode) count their agreement twice.
- **Pairwise only.** `link` decides pairs. It does not cluster them or enforce
  transitivity.
- **One blocking share.** The posterior divides by a single candidate share,
  even when blocking rules differ widely in how selective they are.
- **Small populations.** Below 25 records there is no meaningful random pair,
  so u is fitted from the candidates under the classical posterior, and
  decisions are less informed.
- **In memory, one core.** FEBRL4's 185,046 pairs take a few seconds. There is
  no SQL or Spark backend.

## Contributing

Issues and pull requests are welcome. See `CONTRIBUTING.md`. Any change to the
statistics needs a test that fails without it.

## Changelog

See `CHANGELOG.md`.

## Where it comes from

`lodge-linkage` is the statistical lane of entity resolution in
[Lodge](https://lodgelabs.ai), where it scores structured records cheaply
before anything uncertain goes to a learned model or a person. Lodge runs on
this exact package.

## From Lodge

`lodge-linkage` is maintained by [Lodge](https://lodgelabs.ai), which
runs it in production. Lodge's other open-source pieces:

- [`lodge-egress`](https://github.com/lodge-data/lodge-egress): SSRF-safe outbound HTTP
- [`lodge-verbatim`](https://github.com/lodge-data/lodge-verbatim): prove a quoted passage is really in its source
- [`lodge-mutation-gate`](https://github.com/lodge-data/lodge-mutation-gate): fail a PR whose new guard lines no test covers
- [`gpu-graph`](https://github.com/lodge-data/gpu-graph): million-node graphs in the browser,
  live in the [quantum exposure map](https://quantum.lodgelabs.ai)

## License

Apache-2.0. See `LICENSE`.
