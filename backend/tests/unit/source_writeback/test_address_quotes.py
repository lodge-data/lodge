"""Paperless Parts quotes: only the status is written, by quote number and revision."""

from __future__ import annotations

import pytest

from backend.modules.ontology.source_writeback.address_erp import (
    PAPERLESS_QUOTES_PATH,
    PaperlessQuoteAddresser,
)
from backend.modules.ontology.source_writeback.addressing import Unaddressable
from backend.tests.unit.source_writeback.test_address_records import _row, _table, _writes

RECORD = {"number": 1042, "revision_number": 2, "status": "outstanding", "customer": "Acme"}


def _quote_row() -> dict:
    return _row(RECORD, number=1042, revision_number=2, status="outstanding", customer="Acme")


def test_a_quote_status_is_written_by_number_and_revision() -> None:
    call = PaperlessQuoteAddresser().address(
        None, _writes(_table(PAPERLESS_QUOTES_PATH), _quote_row(), {"status": "Lost"})
    )

    assert call.record_type == "Quote"
    assert call.record == {"number": "1042", "revision": 2, "status": "lost"}
    assert call.locations == {"status": "Paperless Parts quote 1042 revision 2, status"}
    assert PaperlessQuoteAddresser.conflict_checked is False


@pytest.mark.parametrize(
    ("column", "value", "message"),
    [
        ("customer", "Beta", "only a quote's status"),
        ("status", "won", "accepts a quote status"),
    ],
)
def test_other_quote_fields_and_unknown_statuses_are_refused(
    column: str, value: str, message: str
) -> None:
    with pytest.raises(Unaddressable, match=message):
        PaperlessQuoteAddresser().address(
            None, _writes(_table(PAPERLESS_QUOTES_PATH), _quote_row(), {column: value})
        )


def test_the_orders_table_is_not_a_quotes_table() -> None:
    with pytest.raises(Unaddressable, match="not the Paperless Parts quotes table"):
        PaperlessQuoteAddresser().address(
            None,
            _writes(
                _table("https://api.paperlessparts.com/v1/orders/public"),
                _quote_row(),
                {"status": "lost"},
            ),
        )
