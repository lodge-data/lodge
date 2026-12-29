"""Notes that explain the data are flagged; labels, records and page states are not."""

from __future__ import annotations

import pytest

from backend.modules.app_workspaces.screen_text_findings import screen_text_findings
from backend.modules.app_workspaces.static_analysis import analyze_sources


@pytest.mark.parametrize(
    "markup",
    [
        '<p className="note">Based on the uploaded snapshot, not a live system.</p>',
        '<Section title="Overdue" description="Promised date has passed; the order is not in." />',
        "const s = { subtitle: 'Orders whose expected date is after the promise' };",
        "<p>\n  Updated from the sheet on {day} and left out every closed row\n</p>",
    ],
)
def test_flags_sentences_that_explain_the_data(markup: str) -> None:
    files = {"src/App.tsx": markup}
    assert [f.kind for f in screen_text_findings(files)] == ["explanatory_text"]
    assert "explanatory_text" in {f.kind for f in analyze_sources(files, {})}


@pytest.mark.parametrize(
    "markup",
    [
        "<h1>Supplier orders</h1><p>{order.supplier} · {order.item}</p>",
        '<p role="alert">Orders did not load. Try again in a minute or so.</p>',
        "<p>Delete this receipt? It leaves every list uploaded this month.</p>",
        "<p>Send the order to the supplier once the buyer has approved it.</p>",
        '<p className="empty">No order is late today, so there is nothing here.</p>',
        "<span>{items.filter((item) => item.late && item.open && item.mine).length} late</span>",
    ],
)
def test_leaves_labels_records_and_page_states_alone(markup: str) -> None:
    assert screen_text_findings({"src/App.tsx": markup}) == []
