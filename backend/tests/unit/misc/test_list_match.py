"""The free two-list matcher: normalization, the FS waterfall, and its limits."""

from __future__ import annotations

import hashlib
import random

import pytest

from backend.modules.list_match.normalize import (
    normalize_address,
    normalize_name,
    normalize_postal_code,
)
from backend.modules.list_match.run import (
    EXAMPLE_LIMIT,
    MAX_FIELD_CHARS,
    MAX_ROWS,
    EmbeddingPrice,
    ListMatchCostCapExceeded,
    ListMatchInputError,
    run_list_match,
)

PRICE = EmbeddingPrice(model="test-embedder", usd_per_million_tokens=0.02)


def _trigram_embed(texts: list[str]) -> list[list[float]]:
    """A deterministic stand-in for the hosted embedder: hashed character trigrams."""
    vectors = []
    for text in texts:
        vector = [0.0] * 256
        padded = f"  {text}  "
        for index in range(len(padded) - 2):
            digest = hashlib.sha256(padded[index : index + 3].encode()).digest()
            vector[digest[0]] += 1.0
        vectors.append(vector)
    return vectors


def _tokens(texts) -> int:
    return sum(len(text) // 4 + 1 for text in texts)


def _run(list_a, list_b, **overrides):
    options = {
        "embed_texts": _trigram_embed,
        "count_tokens": _tokens,
        "tokens_exact": True,
        "price": PRICE,
        "cost_cap_usd": 1.0,
    }
    options.update(overrides)
    return run_list_match(list_a, list_b, **options)


_FIRST = (
    "Northwind Bluebird Cedar Summit Harbor Granite Prairie Riverside Lakeview Ironwood Maple "
    "Pioneer Keystone Silverline Redwood Copper Falcon Evergreen Highland Oakridge Sterling Beacon "
    "Meridian Atlas Juniper Willow Crescent Liberty Frontier Heritage Coastal Valley Badger Hilltop"
).split()
_TRADE = (
    "Supply|Logistics|Dental|Bakery|Machine Works|Plumbing|Electric|Hardware|Printing|Roofing|"
    "Pharmacy|Brewing|Welding|Foods|Plastics|Signs|Farms|Packaging|Landscaping|Auto Parts"
).split("|")
_STREET = "Main Oak Washington Lake Hill Park Pine Elm Church Market Mill River".split()
_TOWNS = [("Madison", "53703"), ("Chicago", "60606"), ("Boston", "02110"), ("Omaha", "68102")]


def _population(count: int, seed: int) -> list[dict[str, str]]:
    rng = random.Random(seed)
    rows, seen = [], set()
    while len(rows) < count:
        name = f"{rng.choice(_FIRST)} {rng.choice(_TRADE)}"
        town, postal = rng.choice(_TOWNS)
        if (name, town) in seen:
            continue
        seen.add((name, town))
        rows.append(
            {
                "name": name,
                "address": f"{rng.randrange(10, 9900)} {rng.choice(_STREET)} Street",
                "city": town,
                "postal_code": postal,
            }
        )
    return rows


def test_names_drop_case_punctuation_and_legal_forms() -> None:
    assert normalize_name("The ACME Widgets, Inc.") == "acme widgets"
    assert normalize_name("Acme Widgets Corporation") == "acme widgets"
    assert normalize_name("Smith & Sons LLC") == "smith and sons"
    assert normalize_name("Company") == "company"
    assert normalize_name("Café Rouge") == "cafe rouge"


def test_addresses_spell_out_street_types() -> None:
    assert normalize_address("12 Main St., Ste 4") == normalize_address("12 Main Street Suite 4")
    assert normalize_address("400 N. Lake Blvd") == "400 north lake boulevard"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("02110", "02110"),
        ("2110", "02110"),
        ("02110-1234", "02110"),
        ("1608-7995", "01608"),
        ("016087995", "01608"),
        ("K1A 0B1", "k1a0b1"),
        ("", ""),
    ],
)
def test_postal_codes_survive_spreadsheet_damage(raw: str, expected: str) -> None:
    assert normalize_postal_code(raw) == expected


def test_messy_duplicates_match_with_field_evidence() -> None:
    crm = _population(200, seed=1)
    billing = [
        {
            "name": row["name"].upper() + " LLC",
            "address": row["address"].replace("Street", "St."),
            "city": row["city"].lower(),
            "postal_code": row["postal_code"].lstrip("0"),
        }
        for row in crm[:120]
    ] + _population(60, seed=2)

    result = _run(crm, billing)

    pairs = {(match["a_row"], match["b_row"]) for match in result["matches"]}
    true_pairs = {(index, index) for index in range(120)}
    assert pairs - true_pairs == set()
    assert len(pairs) >= 110
    first = result["matches"][0]
    assert first["probability"] >= 0.99
    assert [item["field"] for item in first["evidence"]] == [
        "name",
        "address",
        "city",
        "postal_code",
    ]
    assert first["evidence"][0]["level"] == "same"
    assert first["evidence"][0]["weight_bits"] > 0
    # A postal code on both rows makes the city redundant, so it carries no weight.
    assert first["evidence"][2] == {"field": "city", "level": "blank", "weight_bits": 0.0}


def test_misspelled_name_at_the_same_address_needs_judgment_not_a_verdict() -> None:
    crm = _population(120, seed=3)
    target = crm[0]
    billing = _population(80, seed=4) + [
        dict(target, name=target["name"][:-2] + target["name"][-1:] * 2)
    ]

    result = _run(crm, billing)

    typo_row = len(billing) - 1
    assert all(match["b_row"] != typo_row for match in result["matches"])
    examples = result["needs_judgment"]["examples"]
    assert result["needs_judgment"]["count"] >= 1
    assert any(example["b_row"] == typo_row and example["a_row"] == 0 for example in examples)


def test_same_name_at_a_different_address_is_never_an_automatic_match() -> None:
    crm = _population(120, seed=5)
    other_site = dict(crm[0], address="9999 Faraway Road", postal_code="99501", city="Anchorage")
    result = _run(crm, _population(80, seed=6) + [other_site])

    other_row = 80
    assert all(match["b_row"] != other_row for match in result["matches"])


def test_rows_without_a_name_are_counted_not_matched() -> None:
    crm = _population(40, seed=7) + [{"name": "  ", "address": "1 Main Street"}]
    result = _run(crm, _population(40, seed=7))
    assert result["lists"]["a"] == {"rows": 41, "rows_without_name": 1}
    assert all(match["a_row"] != 40 for match in result["matches"])


def test_examples_are_capped_and_counts_are_complete() -> None:
    crm = _population(150, seed=8)
    billing = [dict(row, name=row["name"] + "x") for row in crm]
    result = _run(crm, billing)
    assert result["needs_judgment"]["count"] > EXAMPLE_LIMIT
    assert len(result["needs_judgment"]["examples"]) == EXAMPLE_LIMIT
    assert all(example["reason"] for example in result["needs_judgment"]["examples"])


def test_cost_cap_refuses_before_anything_is_embedded() -> None:
    embedded: list[str] = []

    def recording_embed(texts):
        embedded.extend(texts)
        return _trigram_embed(texts)

    with pytest.raises(ListMatchCostCapExceeded, match="over the free tool"):
        _run(
            _population(30, seed=9),
            _population(30, seed=10),
            embed_texts=recording_embed,
            count_tokens=lambda texts: 10_000_000,
            cost_cap_usd=0.02,
        )
    assert embedded == []


def test_cost_is_reported_from_counted_tokens() -> None:
    result = _run(
        _population(30, seed=11), _population(30, seed=12), count_tokens=lambda texts: 50_000
    )
    assert result["cost"] == {
        "embedding_model": "test-embedder",
        "embedding_tokens": 50_000,
        "embedding_tokens_exact": True,
        "embedding_cost_usd": 0.001,
        "cost_cap_usd": 1.0,
    }


def test_identical_texts_are_embedded_once() -> None:
    calls: list[int] = []

    def counting_embed(texts):
        calls.append(len(texts))
        return _trigram_embed(texts)

    rows = _population(30, seed=13)
    _run(rows, rows + rows, embed_texts=counting_embed)
    assert sum(calls) == 30


def test_too_many_rows_and_overlong_fields_are_refused_not_cut() -> None:
    with pytest.raises(ListMatchInputError, match="up to 5,000"):
        _run([{"name": "a"}] * (MAX_ROWS + 1), [{"name": "a"}])
    with pytest.raises(ListMatchInputError, match="Row 2 of list B"):
        _run(
            [{"name": "a"}], [{"name": "a"}, {"name": "b", "address": "x" * (MAX_FIELD_CHARS + 1)}]
        )
    with pytest.raises(ListMatchInputError, match="no rows"):
        _run([], [{"name": "a"}])
