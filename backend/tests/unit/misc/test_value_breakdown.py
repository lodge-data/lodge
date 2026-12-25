"""How a derived value's readable contributors group into a breakdown."""

from __future__ import annotations

import uuid
from dataclasses import replace

import pytest
from fastapi import HTTPException

from backend.modules.lineage.value_breakdown import (
    Contributor,
    Population,
    Related,
    compute_breakdown,
)
from backend.modules.lineage.value_breakdown_models import BreakdownRequest
from backend.modules.lineage.value_breakdown_values import date_of, number_of, property_kind

ATHLETES = {name: uuid.uuid4() for name in ("Colby Winslow", "Kirsa Selby", "Ava Ortiz")}


def _invoice(name: str, amount: object, due: str, state: str, athlete: str | None) -> Contributor:
    return Contributor(
        id=uuid.uuid4(),
        kind="entity",
        name=name,
        type="invoice",
        type_label="Invoice",
        state=state,
        state_label=state.title(),
        properties={"amount": amount, "due_date": due, "note": "x"},
        related={"invoice_athlete": Related(ATHLETES[athlete], athlete)} if athlete else {},
        read=("due_date", "amount"),
    )


def _population(
    contributors: list[Contributor], withheld: dict[str, int] | None = None
) -> Population:
    return Population(
        contributors=contributors,
        value_types={"amount": "number", "due_date": "date"},
        property_labels={"due_date": "Due date"},
        related_labels={"invoice_athlete": "Athlete"},
        withheld_values=withheld or {},
    )


INVOICES = [
    _invoice("Colby Winslow / installment 1", "1,200.00", "2026-08-30", "open", "Colby Winslow"),
    _invoice("Colby Winslow / installment 2", 800, "2026-09-30", "open", "Colby Winslow"),
    _invoice("Kirsa Selby / 2026-08-14", "$500", "2026-08-14 00:00:00", "paid", "Kirsa Selby"),
    _invoice("Ava Ortiz / installment 1", 300, "2026-09-02", "open", "Ava Ortiz"),
    _invoice("Unlinked", None, "2026-10-01", "open", None),
]


def _request(**overrides: object) -> BreakdownRequest:
    refs = [{"entity_id": str(c.id), "property_names": ["amount", "due_date"]} for c in INVOICES]
    return BreakdownRequest.model_validate({"refs": refs, **overrides})


def test_values_are_read_the_ways_apps_store_them() -> None:
    assert number_of("$1,200.50") == 1200.5
    assert number_of(True) is None
    assert number_of("12 apples") is None
    assert date_of("2026-08-14 00:00:00") == "2026-08-14"
    assert date_of("2026-02-30") is None
    assert property_kind("x", ["1", "2", 3], None) == "number"
    assert property_kind("x", ["2026-01-01", "2026-02-01"], None) == "date"
    assert property_kind("x", ["1"], "string") == "text"


def test_the_measure_is_the_numeric_property_the_app_read_and_totals_cover_readable_values() -> (
    None
):
    result = compute_breakdown(_population(INVOICES, {"amount": 2}), _request())

    measure = result["measure"]
    assert (measure.name, measure.total, measure.counted, measure.withheld) == (
        "amount",
        2800.0,
        4,
        2,
    )
    assert [field.label for field in result["reads"]] == ["Amount", "Due date"]


def test_each_record_opens_on_the_measure_and_names_the_measure_column() -> None:
    result = compute_breakdown(_population(INVOICES), _request())

    assert result["measure"].field == "prop:amount"
    assert {record.property for record in result["records"].items} == {"amount"}
    assert result["measure"].field in {column.name for column in result["fields"]}


def test_a_record_without_the_measure_opens_on_its_first_read_property() -> None:
    note_only = replace(_invoice("Notes", None, "2026-10-01", "open", None), read=("note",))
    result = compute_breakdown(_population([*INVOICES, note_only]), _request())

    assert next(r for r in result["records"].items if r.name == "Notes").property == "note"


def test_dimensions_group_by_status_linked_record_and_month_sorted_by_impact() -> None:
    result = compute_breakdown(_population(INVOICES), _request())

    by_id = {dimension.id: dimension for dimension in result["dimensions"]}
    assert "type" not in by_id  # one record type does not group
    status = by_id["state"]
    assert [(g.key, g.label, g.count, g.total) for g in status.groups] == [
        ("open", "Open", 4, 2300.0),
        ("paid", "Paid", 1, 500.0),
    ]
    athlete = by_id["rel:invoice_athlete"]
    assert [g.label for g in athlete.groups] == [
        "Colby Winslow",
        "Kirsa Selby",
        "Ava Ortiz",
        None,
    ]
    assert athlete.groups[0].entity_id == ATHLETES["Colby Winslow"]
    assert athlete.groups[-1].key == ""  # records with no athlete sort last
    month = by_id["month:due_date"]
    assert month.kind == "month"
    assert {g.key: g.count for g in month.groups} == {"2026-08": 2, "2026-09": 2, "2026-10": 1}
    # A text property with the same value everywhere is not a breakdown.
    assert "prop:note" not in by_id


def test_drilling_in_filters_records_and_drops_the_used_dimension() -> None:
    result = compute_breakdown(
        _population(INVOICES),
        _request(path=[{"dimension": "state", "key": "open"}], limit=2),
    )

    assert result["filtered"] == 4
    assert result["filtered_total"] == 2300.0
    assert all(dimension.id != "state" for dimension in result["dimensions"])
    records = result["records"]
    assert (records.total, records.has_more) == (4, True)
    assert [record.name for record in records.items] == [
        "Colby Winslow / installment 1",
        "Colby Winslow / installment 2",
    ]
    first = records.items[0]
    assert first.measure == 1200.0
    assert first.values["prop:due_date"] == "2026-08-30"
    assert first.values["state"] == "Open"
    assert first.values["rel:invoice_athlete"] == "Colby Winslow"


def test_search_matches_names_and_shown_fields() -> None:
    result = compute_breakdown(_population(INVOICES), _request(search="kirsa"))

    assert [record.name for record in result["records"].items] == ["Kirsa Selby / 2026-08-14"]
    assert result["filtered"] == 5  # search narrows the list, not the breakdown


def test_records_sort_by_a_column_with_blanks_last() -> None:
    result = compute_breakdown(
        _population(INVOICES), _request(sort="field:prop:amount", order="asc")
    )

    assert [record.measure for record in result["records"].items] == [
        300.0,
        500.0,
        800.0,
        1200.0,
        None,
    ]


def test_a_count_has_no_measure_and_a_declared_measure_wins() -> None:
    counted = compute_breakdown(_population(INVOICES), _request(how={"op": "count"}))
    assert counted["measure"] is None
    assert counted["dimensions"][0].groups[0].total is None

    declared = compute_breakdown(
        _population(INVOICES),
        _request(how={"op": "sum", "measure": "amount", "where": "status is open"}),
    )
    assert declared["measure"].name == "amount"


@pytest.mark.parametrize("dimension", ["nope", "prop:", "rel"])
def test_an_unknown_dimension_is_refused(dimension: str) -> None:
    with pytest.raises(HTTPException) as refused:
        compute_breakdown(
            _population(INVOICES), _request(path=[{"dimension": dimension, "key": "x"}])
        )
    assert refused.value.status_code == 422


def test_a_reference_names_exactly_one_record() -> None:
    with pytest.raises(ValueError):
        BreakdownRequest.model_validate({"refs": [{"property_names": ["amount"]}]})
