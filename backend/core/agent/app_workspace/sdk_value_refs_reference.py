"""SDK reference entries for value tags: where a shown value came from."""

from __future__ import annotations

from typing import Any

VALUE_REF_METHODS: list[dict[str, Any]] = [
    {
        "name": "lodgeRef",
        "signature": "lodgeRef(entityOrId, property?)",
        "returns": "{ 'data-lodge-entity', 'data-lodge-property'? } attributes",
        "note": (
            "Spread onto the element that shows a stored value: "
            "<td {...lodgeRef(athlete, 'height_in')}>{athlete.properties.height_in}</td>. "
            "A right-click on it opens Lodge's source menu (the source row in a new tab, "
            "lineage, why it has that value); untagged elements keep the browser menu. "
            "Omit property to tag the record itself (a name cell, a card)."
        ),
    },
    {
        "name": "lodgeRelationshipRef",
        "signature": "lodgeRelationshipRef(relationshipOrId, property?)",
        "note": "The same tag for a relationship or one of its properties.",
    },
    {
        "name": "derivedCount",
        "signature": "derivedCount(entities, { where? })",
        "returns": "{ value: number, from: ValueRef[], how }",
        "note": (
            "A count of a read's records, derived from each record. Pass the records the "
            "figure counts, already filtered, and say the filter in plain words: "
            "derivedCount(openInvoices, { where: 'status is open' })."
        ),
    },
    {
        "name": "derivedSum",
        "signature": "derivedSum(entities, property, { where? })",
        "returns": "{ value: number, from: ValueRef[], how }",
        "note": (
            "The total of a numeric property (numbers and numeric sheet text such as "
            "'$1,200.50'), derived from each value it added. A 'total outstanding' tile is "
            "derivedSum(openInvoices, 'amount', { where: 'status is open' }); the menu then "
            "says 'Sum of Amount over 95 Invoice records where status is open'."
        ),
    },
    {
        "name": "derivedAverage",
        "signature": "derivedAverage(entities, property, { where? })",
        "returns": "{ value: number | null, from: ValueRef[], how }",
        "note": "The mean of a numeric property, derived from each value it averaged.",
    },
    {
        "name": "derivedCompleteness",
        "signature": "derivedCompleteness(entities, properties)",
        "returns": "{ value: 0..1 | null, from: ValueRef[] }",
        "note": (
            "The share of the given properties that are filled in (a 'required fields "
            "50%' figure), derived from every record and property it checked."
        ),
    },
    {
        "name": "derivedValue",
        "signature": (
            "derivedValue(value, from: ValueRef[], how?: { op, measure?, where? })"
        ),
        "note": (
            "Any other figure computed in the app, with the valueRef(...) inputs it read. "
            "Build from from the same records the figure uses; never list a sample. "
            "how says how it was computed (op: count, sum, average, min, max, "
            "completeness or other; measure: the numeric property; where: the filter in "
            "plain words, at most 200 characters)."
        ),
    },
    {
        "name": "lodgeDerivedRef",
        "signature": "lodgeDerivedRef(derived)",
        "note": (
            "Spread onto the element showing a derived figure: "
            "<b {...lodgeDerivedRef(total)}>{fmt(total.value)}</b>. The menu breaks the "
            "figure down for the viewer: how it was computed, its inputs grouped by status, "
            "linked record, category or month with each group's share, and the records, "
            "each opening its own menu. The element carries a short key; the inputs stay in "
            "the app, so large lists are fine."
        ),
    },
    {
        "name": "valueRef",
        "signature": (
            "valueRef(entityOrId, property?) / relationshipValueRef(relationshipOrId, property?)"
        ),
        "returns": "{ entityId | relationshipId, property? }",
        "note": "A plain reference for chart datum metadata or map feature properties.",
    },
    {
        "name": "relationshipValueRef",
        "signature": "relationshipValueRef(relationshipOrId, property?)",
        "returns": "{ relationshipId, property? }",
        "note": "A relationship value reference for chart metadata or map feature properties.",
    },
    {
        "name": "openValueMenu",
        "signature": "openValueMenu(event, refOrDerived)",
        "returns": "boolean",
        "note": (
            "For marks with no element of their own (canvas maps, chart libraries): call it "
            "from the mark's right-click with the pointer event (deck.gl info.srcEvent, "
            "maplibre event.originalEvent, a chart's onContextMenu event) and the mark's "
            "valueRef or derived value. Returns false outside a Lodge host. Nodes and markers "
            "in @lodge/network panes already offer 'Where this came from'."
        ),
    },
]

VALUE_REF_RULE = (
    "Tag every value the app shows from Lodge data with lodgeRef, and every figure "
    "computed from reads with a derived helper and lodgeDerivedRef, so people can see "
    "where it came from. Never write the source into the UI as text (no 'Source: sheet "
    "row 53'); the menu derives it from provenance."
)

__all__ = ["VALUE_REF_METHODS", "VALUE_REF_RULE"]
