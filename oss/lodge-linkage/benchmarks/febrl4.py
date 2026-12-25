"""lodge-linkage against Splink on FEBRL4.

FEBRL4 is the standard synthetic linkage benchmark from the Freely Extensible
Biomedical Record Linkage project: two files of 5,000 person records each, and
every record in file A has exactly one corrupted duplicate in file B (typos,
swapped fields, missing values). The truth is known, so precision and recall
are exact. The data ships inside the ``recordlinkage`` package, so this script
downloads nothing.

Both libraries get the same input: the same records, the same blocking rules
(so they score the same candidate pairs), u estimated from random pairs, and
m fitted by EM without labels. Each library uses its own comparison functions,
which is the honest comparison: those functions are part of what you choose
when you choose a library.

Run it from this directory::

    uv run --no-project --python 3.12 --with "splink>=4,<5" --with recordlinkage \\
        --with .. python febrl4.py --out results.json

Splink 4 depends on python-igraph (GPL). That is fine for a benchmark run and
is exactly why it is not a dependency of lodge-linkage itself.
"""

from __future__ import annotations

import argparse
import json
import platform
import time
from importlib.metadata import version
from pathlib import Path
from typing import Any

from lodge_linkage import (
    MATCH,
    NON_MATCH,
    UNDECIDED,
    Comparison,
    Thresholds,
    block_on,
    candidate_pairs,
    link,
)

FIELDS = (
    "given_name",
    "surname",
    "street_number",
    "address_1",
    "address_2",
    "suburb",
    "postcode",
    "state",
    "date_of_birth",
    "soc_sec_id",
)
# Free-text fields get a CLOSE level; codes and numbers are exact-or-not.
TEXT_FIELDS = {"given_name", "surname", "address_1", "address_2", "suburb"}
BLOCKING_FIELDS = ("given_name", "surname", "date_of_birth", "postcode")
# The library's default tails, passed explicitly so the report states what ran.
THRESHOLDS = Thresholds()


def load() -> tuple[list[dict[str, Any]], set[tuple[str, str]]]:
    """Both files as one list of records, plus the true (a, b) pairs."""
    from recordlinkage.datasets import load_febrl4

    frame_a, frame_b = load_febrl4()
    records: list[dict[str, Any]] = []
    for source, frame in (("a", frame_a), ("b", frame_b)):
        for rec_id, row in frame.iterrows():
            record = {field: _clean(row[field]) for field in FIELDS}
            record["rec_id"] = str(rec_id)
            record["source_dataset"] = source
            records.append(record)
    # rec-1070-org in A matches rec-1070-dup-0 in B.
    truth = {
        (rec_a, rec_b)
        for rec_a in frame_a.index
        for rec_b in (rec_a.replace("-org", "-dup-0"),)
        if rec_b in frame_b.index
    }
    return records, truth


def _clean(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and value != value):
        return None
    text = str(value).strip()
    return text or None


def score(
    outcomes: dict[tuple[str, str], str],
    probabilities: dict[tuple[str, str], float],
    truth: set[tuple[str, str]],
) -> dict[str, Any]:
    """Tail metrics: what each outcome decides, and how often it is right."""
    matches = {pair for pair, outcome in outcomes.items() if outcome == MATCH}
    non_matches = {pair for pair, outcome in outcomes.items() if outcome == NON_MATCH}
    undecided = set(outcomes) - matches - non_matches
    at_half = {pair for pair, p in probabilities.items() if p >= 0.5}
    return {
        "candidate_pairs": len(outcomes),
        "true_pairs_in_candidates": len(truth & set(outcomes)),
        "match_tail": _confusion(matches, truth),
        "non_match_tail": {
            "decided": len(non_matches),
            "true_matches_wrongly_rejected": len(non_matches & truth),
        },
        "undecided": {"pairs": len(undecided), "true_matches": len(undecided & truth)},
        "single_threshold_0_5": _confusion(at_half, truth),
    }


def _tails(probabilities: dict[tuple[str, str], float]) -> dict[tuple[str, str], str]:
    """Splink has no undecided outcome, so read its probabilities with the
    same tail thresholds lodge-linkage uses."""
    return {
        pair: MATCH
        if p >= THRESHOLDS.match
        else NON_MATCH
        if p <= THRESHOLDS.non_match
        else UNDECIDED
        for pair, p in probabilities.items()
    }


def _confusion(predicted: set[tuple[str, str]], truth: set[tuple[str, str]]) -> dict[str, Any]:
    true_positives = len(predicted & truth)
    precision = true_positives / len(predicted) if predicted else 0.0
    recall = true_positives / len(truth)
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "predicted": len(predicted),
        "true_positives": true_positives,
        "false_positives": len(predicted) - true_positives,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }


Outcomes = dict[tuple[str, str], str]
Probabilities = dict[tuple[str, str], float]


def run_lodge_linkage(records: list[dict[str, Any]]) -> tuple[Outcomes, Probabilities, float]:
    started = time.perf_counter()
    by_id = {record["rec_id"]: record for record in records}
    pairs = candidate_pairs(
        by_id,
        [block_on(field) for field in BLOCKING_FIELDS],
        group_of=lambda key: by_id[key]["source_dataset"],
    )
    comparisons = [
        Comparison(field, close_threshold=0.5 if field in TEXT_FIELDS else None) for field in FIELDS
    ]
    sizes = [sum(1 for r in records if r["source_dataset"] == side) for side in ("a", "b")]
    result = link(by_id, pairs, comparisons, THRESHOLDS, comparable_pairs=sizes[0] * sizes[1])
    seconds = time.perf_counter() - started
    outcomes = {_oriented(d.left, d.right): d.outcome for d in result.decisions}
    probabilities = {_oriented(d.left, d.right): d.probability for d in result.decisions}
    return outcomes, probabilities, seconds


def run_splink(records: list[dict[str, Any]]) -> tuple[Outcomes, Probabilities, float]:
    import pandas as pd
    import splink.comparison_library as cl
    from splink import DuckDBAPI, Linker, SettingsCreator, block_on

    started = time.perf_counter()
    frame = pd.DataFrame(records)
    frame_a = frame[frame["source_dataset"] == "a"].reset_index(drop=True)
    frame_b = frame[frame["source_dataset"] == "b"].reset_index(drop=True)
    comparisons = [
        cl.JaroWinklerAtThresholds(field, [0.9]) if field in TEXT_FIELDS else cl.ExactMatch(field)
        for field in FIELDS
    ]
    settings = SettingsCreator(
        link_type="link_only",
        unique_id_column_name="rec_id",
        blocking_rules_to_generate_predictions=[block_on(field) for field in BLOCKING_FIELDS],
        comparisons=comparisons,
    )
    linker = Linker([frame_a, frame_b], settings, db_api=DuckDBAPI())
    linker.training.estimate_probability_two_random_records_match(
        [block_on("given_name", "surname", "date_of_birth")], recall=0.7
    )
    linker.training.estimate_u_using_random_sampling(max_pairs=1e7, seed=1)
    for rule in (block_on("given_name"), block_on("surname"), block_on("postcode")):
        linker.training.estimate_parameters_using_expectation_maximisation(rule)
    predicted = linker.inference.predict(threshold_match_probability=0.0).as_pandas_dataframe()
    seconds = time.perf_counter() - started
    probabilities = {
        _oriented(row.rec_id_l, row.rec_id_r): float(row.match_probability)
        for row in predicted.itertuples()
    }
    return _tails(probabilities), probabilities, seconds


def _oriented(left: str, right: str) -> tuple[str, str]:
    """Order a pair as (file A id, file B id)."""
    return (left, right) if "-org" in left else (right, left)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    records, truth = load()
    report: dict[str, Any] = {
        "dataset": "FEBRL4 (recordlinkage.datasets.load_febrl4), 5,000 + 5,000 records",
        "true_pairs": len(truth),
        "blocking": [f"exact {field}" for field in BLOCKING_FIELDS],
        "thresholds": {"match": THRESHOLDS.match, "non_match": THRESHOLDS.non_match},
        "environment": {
            "python": platform.python_version(),
            "machine": platform.machine(),
            "lodge_linkage": version("lodge-linkage"),
            "splink": version("splink"),
        },
        "results": {},
    }
    for name, runner in (("lodge_linkage", run_lodge_linkage), ("splink", run_splink)):
        outcomes, probabilities, seconds = runner(records)
        report["results"][name] = {
            "seconds": round(seconds, 1),
            **score(outcomes, probabilities, truth),
        }
    args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
