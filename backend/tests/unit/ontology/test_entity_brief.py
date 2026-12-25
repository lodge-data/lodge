"""The brief's arithmetic: grouping, activity, and the named-parts score."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.modules.ontology.entity_types.time_binding import TimeBinding
from backend.modules.ontology.insights.entity_brief import (
    ACTIVE_LINK_CAP,
    LINKED_SCORE_WEIGHT,
    SIGNAL_CAP,
    Neighbour,
    classify_activity,
    group_relationships,
    learned_scores,
    score_band,
    score_brief,
    signal_patterns,
    timed_activity,
)
from backend.modules.ontology.insights.service import parse_glance_properties

NOW = datetime(2026, 9, 18, 12, 0, tzinfo=timezone.utc)


def _n(
    name: str, entity_type: str, relationship_type: str, direction: str = "outgoing", **props
) -> Neighbour:
    return Neighbour(
        entity_id=f"id-{name}",
        name=name,
        entity_type=entity_type,
        relationship_type=relationship_type,
        direction=direction,
        properties=props or None,
    )


class TestGrouping:
    def test_groups_by_type_and_direction_largest_first(self) -> None:
        rows = [
            _n("China", "country", "chokepoint_borders_country"),
            *[_n(c, "commodity", "chokepoint_carries_commodity") for c in ("Oil", "Gas", "Copper")],
            _n("Storm", "natural_hazard", "hazard_threatens_chokepoint", "incoming"),
        ]
        groups = group_relationships(rows)
        assert [(g["relationship_type"], g["direction"], g["total"]) for g in groups] == [
            ("chokepoint_carries_commodity", "outgoing", 3),
            ("chokepoint_borders_country", "outgoing", 1),
            ("hazard_threatens_chokepoint", "incoming", 1),
        ]

    def test_a_bounded_window_reports_the_type_total_it_was_told(self) -> None:
        """Six news rows arrived for a type that has 2,670 edges: the group says
        2,670, and outranks a fully-read group of ten."""

        rows = [
            *[
                _n(f"Headline {i}", "news_item", "news_mentions_country", "incoming")
                for i in range(6)
            ],
            *[
                _n(f"Asset {i}", "infrastructure_asset", "asset_located_in_country", "incoming")
                for i in range(10)
            ],
        ]
        groups = group_relationships(rows, totals={"news_mentions_country": 2670})
        assert [(g["relationship_type"], g["total"], len(g["entities"])) for g in groups] == [
            ("news_mentions_country", 2670, 6),
            ("asset_located_in_country", 10, 6),
        ]

    def test_a_type_read_in_both_directions_does_not_borrow_the_type_total(self) -> None:
        rows = [
            _n("A", "x", "linked", "outgoing"),
            _n("B", "x", "linked", "incoming"),
            _n("C", "x", "linked", "incoming"),
        ]
        groups = group_relationships(rows, totals={"linked": 3})
        assert [(g["direction"], g["total"]) for g in groups] == [("incoming", 2), ("outgoing", 1)]

    def test_a_large_group_keeps_its_total_but_names_only_the_first_few(self) -> None:
        rows = [
            _n(f"Asset {i}", "infrastructure_asset", "asset_located_in_country", "incoming")
            for i in range(40)
        ]
        [group] = group_relationships(rows, per_group=6)
        assert group["total"] == 40
        assert [e["name"] for e in group["entities"]] == [f"Asset {i}" for i in range(6)]


class TestGlance:
    def test_each_member_carries_the_numbers_it_has_in_the_order_asked(self) -> None:
        rows = [
            _n(
                "Copper",
                "commodity",
                "chokepoint_carries_commodity",
                change_pct=4.897,
                price=6.64,
                unit="pound",
            ),
            _n("Wheat", "commodity", "chokepoint_carries_commodity", change_pct="2.793"),
            _n("China", "country", "chokepoint_borders_country", cii_score=29.5),
        ]
        groups = group_relationships(rows, glance_properties=["change_pct", "cii_score", "unit"])
        commodities = next(
            g for g in groups if g["relationship_type"] == "chokepoint_carries_commodity"
        )
        assert [e["glance"] for e in commodities["entities"]] == [
            {"change_pct": 4.897},
            {"change_pct": 2.793},
        ]
        [china] = next(g for g in groups if g["relationship_type"] == "chokepoint_borders_country")[
            "entities"
        ]
        assert china["glance"] == {"cii_score": 29.5}

    def test_no_glance_asked_is_an_empty_glance(self) -> None:
        [group] = group_relationships([_n("Copper", "commodity", "r", change_pct=4.9)])
        assert group["entities"][0]["glance"] == {}

    def test_parse_trims_dedupes_and_caps(self) -> None:
        assert parse_glance_properties(" change_pct, cii_score,,change_pct ") == [
            "change_pct",
            "cii_score",
        ]
        assert parse_glance_properties(None) == []
        assert len(parse_glance_properties(",".join(f"p{i}" for i in range(20)))) == 8


class TestActivity:
    def test_ended_in_the_future_is_active(self) -> None:
        assert (
            classify_activity(NOW - timedelta(days=3), NOW + timedelta(days=1), now=NOW) == "active"
        )

    def test_ended_last_week_is_recent_and_ended_last_season_is_history(self) -> None:
        assert classify_activity(None, NOW - timedelta(days=5), now=NOW) == "recent"
        assert classify_activity(None, NOW - timedelta(days=60), now=NOW) is None

    def test_open_ended_start_is_active_only_for_a_fortnight(self) -> None:
        """An advisory with an issue date and no expiry is current for two weeks,
        then recent, then history -- never active forever."""

        assert classify_activity(NOW - timedelta(days=10), None, now=NOW) == "active"
        assert classify_activity(NOW - timedelta(days=20), None, now=NOW) == "recent"
        assert classify_activity(NOW - timedelta(days=45), None, now=NOW) is None

    def test_a_future_start_is_not_yet_anything(self) -> None:
        assert classify_activity(NOW + timedelta(days=2), None, now=NOW) is None

    def test_timed_activity_reads_through_the_type_binding_and_skips_untimed_types(self) -> None:
        bindings = {"natural_hazard": TimeBinding("occurred_at", "expires_at")}
        rows = [
            _n(
                "Typhoon",
                "natural_hazard",
                "hazard_threatens_chokepoint",
                "incoming",
                occurred_at="2026-09-17T00:00:00Z",
                expires_at="2026-09-20T00:00:00Z",
            ),
            _n(
                "Old flood",
                "natural_hazard",
                "hazard_threatens_chokepoint",
                "incoming",
                occurred_at="2026-08-30T00:00:00Z",
                expires_at="2026-09-01T00:00:00Z",
            ),
            _n(
                "China", "country", "chokepoint_borders_country", occurred_at="2026-09-17T00:00:00Z"
            ),
        ]
        activity = timed_activity(rows, bindings, now=NOW)
        assert [row["name"] for row in activity["active"]] == ["Typhoon"]
        assert activity["active"][0]["ends"] == "2026-09-20T00:00:00+00:00"
        assert activity["recent_count"] == 1

    def test_coverage_edges_are_signals_not_activity(self) -> None:
        """A headline naming a chokepoint this week is timed and current, but
        it is not something happening TO the chokepoint; excluded by its
        relationship type it neither counts as active nor as recent."""

        bindings = {"news_item": TimeBinding("published_at", None)}
        rows = [
            _n(
                "China warns on Bohai",
                "news_item",
                "news_mentions_route_chokepoint",
                "incoming",
                published_at="2026-09-17T00:00:00Z",
            ),
        ]
        assert timed_activity(rows, bindings, now=NOW)["active"] != []
        excluded = timed_activity(
            rows,
            bindings,
            now=NOW,
            exclude_relationship_types=frozenset({"news_mentions_route_chokepoint"}),
        )
        assert excluded == {"active": [], "recent_count": 0}

    def test_open_ended_active_rows_sort_last_as_the_most_current(self) -> None:
        bindings = {"event": TimeBinding("published_at", "expires_at")}
        rows = [
            _n("Open", "event", "event_occurs_in_country", published_at="2026-09-17T00:00:00Z"),
            _n(
                "Closing",
                "event",
                "event_occurs_in_country",
                published_at="2026-09-17T00:00:00Z",
                expires_at="2026-09-19T00:00:00Z",
            ),
        ]
        assert [r["name"] for r in timed_activity(rows, bindings, now=NOW)["active"]] == [
            "Open",
            "Closing",
        ]


class TestScore:
    def test_nothing_observed_is_no_score_not_a_calm_zero(self) -> None:
        assert (
            score_brief(
                score_property="cii_score",
                own_properties={},
                neighbours=[],
                active_count=0,
                signal_count=0,
            )
            is None
        )

    def test_linked_score_takes_the_worst_reading_and_names_its_source(self) -> None:
        rows = [
            _n("China", "country", "chokepoint_borders_country", cii_score=29.5),
            _n("Somalia", "country", "chokepoint_borders_country", cii_score="81"),
        ]
        score = score_brief(
            score_property="cii_score",
            own_properties=None,
            neighbours=rows,
            active_count=0,
            signal_count=0,
        )
        assert score is not None
        [part] = score["components"]
        assert (part["source"], part["value"], part["readings"]) == ("Somalia", 81.0, 2)
        assert part["contribution"] == 81 * LINKED_SCORE_WEIGHT
        assert score["value"] == 40.5 and score["band"] == "elevated"

    def test_parts_are_capped_and_the_total_never_passes_one_hundred(self) -> None:
        rows = [_n("X", "country", "r", cii_score=100)]
        score = score_brief(
            score_property="cii_score",
            own_properties=None,
            neighbours=rows,
            active_count=9,
            signal_count=99,
        )
        assert score is not None
        by_key = {part["key"]: part["contribution"] for part in score["components"]}
        assert by_key["active_links"] == ACTIVE_LINK_CAP
        assert by_key["signals"] == SIGNAL_CAP
        assert score["value"] == 100.0 and score["band"] == "severe"

    def test_a_boolean_or_word_is_not_a_reading(self) -> None:
        rows = [_n("A", "country", "r", cii_score=True), _n("B", "country", "r", cii_score="high")]
        assert (
            score_brief(
                score_property="cii_score",
                own_properties=None,
                neighbours=rows,
                active_count=0,
                signal_count=0,
            )
            is None
        )

    def test_bands(self) -> None:
        assert [score_band(v) for v in (0, 24.9, 25, 49.9, 50, 74.9, 75, 100)] == [
            "low",
            "low",
            "elevated",
            "elevated",
            "high",
            "high",
            "severe",
            "severe",
        ]


class TestLearnedScores:
    def test_every_numeric_score_property_is_listed_in_order(self) -> None:
        assert learned_scores(
            {"risk_score": "0.82", "cii_score": 29.5, "name": "x", "band_score": "n/a"}
        ) == [
            {"property": "cii_score", "value": 29.5},
            {"property": "risk_score", "value": 0.82},
        ]


class TestSignalPatterns:
    def test_longest_first_short_names_dropped_and_own_name_always_kept(self) -> None:
        rows = [
            _n("Oil", "commodity", "r"),
            _n("Natural Gas", "commodity", "r"),
            _n("China", "country", "r"),
        ]
        assert signal_patterns("Bohai Strait", (row.name for row in rows)) == [
            "Bohai Strait",
            "Natural Gas",
            "China",
        ]
        many = [_n(f"Neighbour number {i:02d}", "t", "r") for i in range(30)]
        kept = signal_patterns("Hub", (row.name for row in many), limit=5)
        assert len(kept) == 5 and "Hub" not in kept  # three letters: too short to search for
        kept = signal_patterns("Hub of Everything", (row.name for row in many), limit=5)
        assert kept[0] == "Hub of Everything" and len(kept) == 5


def test_grouped_neighbours_carry_their_surroundings() -> None:
    from backend.modules.ontology.insights.entity_brief import Neighbour, group_relationships

    wheat = Neighbour(
        entity_id="w1",
        name="Wheat",
        entity_type="commodity",
        relationship_type="instrument_tracks_commodity",
        direction="outgoing",
        active_count=3,
        mention_count=12,
    )
    [group] = group_relationships([wheat])
    assert group["entities"][0]["active_count"] == 3
    assert group["entities"][0]["mention_count"] == 12
