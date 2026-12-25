"""Regression vectors for the established Python provenance fingerprint."""

from datetime import UTC, date, datetime
from decimal import Decimal

from backend.core.ontology.provenance.properties import value_fingerprint


def test_value_fingerprint_preserves_pre_native_contract() -> None:
    vectors = {
        "nested": (
            {"z": [1, 2.0, True, {"a": False}], "a": None},
            "057cbe2a19f5dc7c30e95f72a471b9717acb2083df631956b5ebda00a772a428",
        ),
        "unicode_and_key_order": (
            {"é": "é", "long": {"b": 1, "a": 2}, "a": []},
            "371ce692b600044adcfb06049c9813d820cd5a06c5a12f2a0384702f8e1a7fa7",
        ),
        "decimal": (
            Decimal("1.2300"),
            "30fcbaa13dbab02ab36a7872c4b0ad5abfa169b30aae5b418382e2749926e277",
        ),
        "float_exponent": (
            1e-6,
            "1187132475a4431d8ce6b306fecd75b877993db3279c7769716dacb5ed57e6b7",
        ),
        "bool": (True, "b5bea41b6c623f7c09f1bf24dcae58ebab3c0cdd90ad966bc43a45b44867e12b"),
        "null": (None, "74234e98afe7498fb5daf1f36ac2d78acc339464f950703b8c019892f982b90b"),
        "decimal_nonfinite": (
            Decimal("NaN"),
            "74234e98afe7498fb5daf1f36ac2d78acc339464f950703b8c019892f982b90b",
        ),
        "blank": ("", "12ae32cb1ec02d01eda3581b127c1fee3b0dc53572ed6baf239721a03d82e126"),
        "date": (
            date(2025, 1, 2),
            "4af6547053b7f393d82b8e5e213c362c18ce9f965b6bd852151dd5e54dbc0b70",
        ),
        "datetime": (
            datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC),
            "f5d60100288818fed7e97e8625233fc9a13820a31000f3faf893d51ef751e3fd",
        ),
    }
    for value, expected in vectors.values():
        assert value_fingerprint(value) == expected
