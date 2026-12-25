"""External applications are governed project assets, not Lodge product source."""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]


def test_external_apps_are_not_embedded_in_product_repository() -> None:
    assert not (REPO_ROOT / "external-apps").exists(), (
        "external applications must live in governed project/workspace assets; "
        "do not commit an external-apps directory to the Lodge product repository"
    )
