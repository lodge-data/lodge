"""HubSpot and Salesloft explain sign-in, the account role needed, and how to pick records."""

from backend.core.connectors.sources.hubspot import HubSpotSource
from backend.core.connectors.sources.salesloft import SalesloftSource
from backend.core.connectors.writers import write_record_types


def guide_text(source):
    guide = source.spec().setup_guide
    assert guide is not None
    assert not [step for step in guide.steps if "—" in step or "–" in step]
    return " ".join(guide.steps)


def test_hubspot_guide_names_the_role_the_click_paths_and_the_objects():
    text = guide_text(HubSpotSource)
    assert "Super Admin" in text and "HubSpot Marketplace Access" in text
    assert "Users & Teams" in text
    assert "Record types" in text and "Integrations, then Connected Apps" in text
    assert HubSpotSource.spec().setup_guide.console_url == "https://app.hubspot.com/"


def test_salesloft_guide_says_plainly_that_outreach_cannot_be_paused():
    text = guide_text(SalesloftSource)
    assert "cannot pause a person inside a cadence" in text
    assert "Remove from cadence" in text and "do_not_contact" in text
    assert "team admin" in text


def test_salesloft_removal_is_labelled_as_keeping_history():
    kinds = {kind.name: dict(kind.action_labels) for kind in write_record_types("salesloft")}
    assert kinds["CadenceMembership"] == {
        "create": "Add to cadence",
        "remove": "Remove from cadence (history kept)",
    }
