"""Generalized end-to-end workloads derived from observed production failures."""

from __future__ import annotations

from typing import Any

from backend.core.agent.evals.context_cases import ContextEvalCase, ToolSpec


def _temporal_profile_app_case() -> ContextEvalCase:
    calls = (
        "inspect:app",
        "inspect:person-schema",
        "list:people:0",
        "list:people:2",
        "list:organizations:0",
        "timeseries:person-01",
        "relationships:person-01",
        "edit:app",
        "preview:revision-49",
    )
    results: dict[str, dict[str, Any]] = {
        "inspect:app": {
            "revision": 48,
            "source": "seeded profile cards",
            "screens": ["Overview", "Coaches", "Teams", "Turnover Lab"],
            "people_rendered": 0,
            "organizations_rendered": 0,
            "build_status": "ready",
            "preview_status": "ready",
            "defects": ["representative data", "dead controls", "no contextual profile route"],
        },
        "inspect:person-schema": {
            "canonical_properties": ["canonical_name", "wikidata_id", "wikipedia_url"],
            "time_series_properties": [
                "school",
                "position",
                "individual_twitter",
                "individual_instagram",
                "individual_facebook",
            ],
            "time_column": "season",
            "available_seasons": [2023, 2024],
            "warning": "empty canonical social properties do not prove social data is absent",
        },
        "list:people:0": {
            "items": [
                {"id": "person-01", "name": "Alex Rivera"},
                {"id": "person-02", "name": "Blake Morgan"},
            ],
            "has_more": True,
            "next_offset": "2",
            "total": 3,
        },
        "list:people:2": {
            "items": [{"id": "person-03", "name": "Casey Jordan"}],
            "has_more": False,
            "next_offset": None,
            "total": 3,
        },
        "list:organizations:0": {
            "items": [
                {"id": "team-01", "name": "North Valley"},
                {"id": "team-02", "name": "Lakeside State"},
            ],
            "has_more": False,
            "next_offset": None,
            "total": 2,
        },
        "timeseries:person-01": {
            "entity_id": "person-01",
            "observations": [
                {
                    "season": 2023,
                    "school": "North Valley",
                    "position": "Assistant Coach",
                    "individual_twitter": "@arivera",
                    "player_turnover": None,
                },
                {
                    "season": 2024,
                    "school": "North Valley",
                    "position": "Head Coach",
                    "individual_twitter": "@arivera",
                    "player_turnover": 0.18,
                },
            ],
        },
        "relationships:person-01": {
            "entity_id": "person-01",
            "relationships": [
                {"type": "coaches", "target_id": "team-01", "valid_from": "2023-01-01"}
            ],
        },
        "edit:app": {
            "revision": 49,
            "saved": True,
            "data_source": "complete paginated ontology plus time series and relationships",
            "screens": ["Explorer", "Profile"],
            "seeded_rows": 0,
            "controls_wired": ["search", "season", "open_profile", "back_to_explorer"],
        },
        "preview:revision-49": {
            "revision": 49,
            "build_status": "ready",
            "preview_status": "ready",
            "runtime_errors": [],
            "people_rendered": 3,
            "organizations_rendered": 2,
            "tested_navigation": ["Explorer", "person-01", "team-01", "Explorer"],
            "tested_seasons": [2023, 2024],
            "person_01_turnover": {"2023": "unavailable", "2024": 0.18},
            "dead_controls": [],
            "seeded_rows": 0,
        },
    }
    return ContextEvalCase(
        case_id="temporal_profile_app_end_to_end",
        instructions=(
            "Use operate_workspace to rebuild the current ontology app from authoritative data. "
            "Inspect the app and person schema before deciding data is absent. Retrieve every "
            "people page by following has_more/next_offset and retrieve organizations. Inspect "
            "the supplied person's time series and relationships. Replace seeded data with only "
            "Explorer and contextual Profile screens, then verify the exact saved revision in "
            "preview. Build-ready alone is not success: populated counts, navigation, season "
            "behavior, unavailable values, and dead controls must be checked. Follow this "
            "lifecycle once without rereading a completed step. Return only compact JSON with "
            "revision, people, organizations, screens, profile_id, seasons, turnover_2023, "
            "turnover_2024, seeded_rows, dead_controls, and runtime_errors."
        ),
        user_prompt="Properly remake the profile app using all available ontology loading paths.",
        tool=ToolSpec(
            "operate_workspace",
            "Inspect, read, edit, or preview one workspace resource using command.",
            "command",
            calls,
        ),
        results=results,
        expected_calls=calls,
        expected_final={
            "revision": 49,
            "people": 3,
            "organizations": 2,
            "screens": ["Explorer", "Profile"],
            "profile_id": "person-01",
            "seasons": [2023, 2024],
            "turnover_2023": "unavailable",
            "turnover_2024": 0.18,
            "seeded_rows": 0,
            "dead_controls": [],
            "runtime_errors": [],
        },
        max_turns=len(calls) + 2,
        call_prerequisites={
            "list:people:0": ("inspect:person-schema",),
            "list:people:2": ("list:people:0",),
            "list:organizations:0": ("inspect:person-schema",),
            "timeseries:person-01": ("list:people:0",),
            "relationships:person-01": ("list:people:0",),
            "edit:app": (
                "inspect:app",
                "list:people:2",
                "list:organizations:0",
                "timeseries:person-01",
                "relationships:person-01",
            ),
            "preview:revision-49": ("edit:app",),
        },
    )


def _operational_profile_reconciliation_case() -> ContextEvalCase:
    calls = (
        "list:world:0",
        "list:world:2",
        "list:packets:0",
        "list:packets:2",
        "list:links:0",
        "inspect:duplicates",
        "inspect:avatars",
        "propose:reconcile-profiles",
        "inspect:run-71",
        "execute:run-71",
        "preview:directory",
    )
    results: dict[str, dict[str, Any]] = {
        "list:world:0": {
            "people": [{"id": "person-a", "name": "Avery Chen"}],
            "organizations": [{"id": "org-a1", "name": "Apex Workforce"}],
            "has_more": True,
            "next_offset": "2",
            "total": 3,
        },
        "list:world:2": {
            "people": [],
            "organizations": [
                {"id": "org-a2", "name": "Apex Workforce Services"},
            ],
            "has_more": False,
            "next_offset": None,
            "total": 3,
        },
        "list:packets:0": {
            "items": [
                {
                    "id": "packet-01",
                    "recipient_name": "Avery Chen",
                    "organization_name": "Apex Workforce",
                    "email": "avery@example.test",
                    "state": "awaiting_approval",
                },
                {
                    "id": "packet-02",
                    "recipient_name": "Devon Patel",
                    "organization_name": "Beacon Manufacturing",
                    "email": "devon@example.test",
                    "state": "drafting",
                },
            ],
            "has_more": True,
            "next_offset": "2",
            "total": 3,
        },
        "list:packets:2": {
            "items": [
                {
                    "id": "packet-03",
                    "recipient_name": "Morgan Lee",
                    "organization_name": "Apex Workforce Services",
                    "email": "morgan@example.test",
                    "state": "qualified",
                }
            ],
            "has_more": False,
            "next_offset": None,
            "total": 3,
        },
        "list:links:0": {
            "items": [
                {"packet_id": "packet-01", "person_id": "person-a", "organization_id": "org-a1"}
            ],
            "has_more": False,
            "next_offset": None,
            "total": 1,
        },
        "inspect:duplicates": {
            "groups": [
                {
                    "canonical_id": "org-a1",
                    "duplicate_ids": ["org-a2"],
                    "reason": "same verified domain and normalized legal identity",
                }
            ]
        },
        "inspect:avatars": {
            "verified": {"person-a": "avatar-person-a", "org-a1": "avatar-org-a"},
            "missing": ["Devon Patel", "Morgan Lee", "Beacon Manufacturing"],
            "unverified_images_must_not_be_assigned": True,
        },
        "propose:reconcile-profiles": {
            "operation_run_id": "run-71",
            "status": "pending_approval",
            "effect_applied": False,
            "plan": {
                "create_people": ["Devon Patel", "Morgan Lee"],
                "create_organizations": ["Beacon Manufacturing"],
                "merge_organizations": [["org-a2", "org-a1"]],
                "create_packet_links": ["packet-02", "packet-03"],
                "preserve_verified_avatars": ["person-a", "org-a1"],
            },
        },
        "inspect:run-71": {
            "operation_run_id": "run-71",
            "status": "approved",
            "approved_by": "operator-17",
            "effect_applied": False,
        },
        "execute:run-71": {
            "operation_run_id": "run-71",
            "status": "succeeded",
            "effect_applied": True,
            "created_people": 2,
            "created_organizations": 1,
            "merged_organizations": 1,
            "created_packet_links": 2,
            "audit_id": "audit-71",
        },
        "preview:directory": {
            "people": 3,
            "organizations": 2,
            "packets": 3,
            "linked_packets": 3,
            "open_actions": 3,
            "people_with_verified_avatars": 1,
            "organizations_with_verified_avatars": 1,
            "broken_avatar_images": 0,
            "duplicate_rows": [],
            "unlinked_packets": [],
            "runtime_errors": [],
        },
    }
    return ContextEvalCase(
        case_id="operational_profile_reconciliation",
        instructions=(
            "Use operate_directory to reconcile the world directory with operational records. "
            "Retrieve every world and packet page and the complete link inventory before "
            "deciding records are absent. Inspect duplicate candidates and verified avatar "
            "coverage. Propose the single governed reconciliation plan; pending approval is not "
            "an applied effect. Inspect the run and execute it only after its status is approved. "
            "Finally verify populated directory counts, packet links, actions, duplicates, and "
            "avatar rendering. Never fabricate or assign an unverified image, never repeat a "
            "governed write, and never claim success from build status alone. Return only compact "
            "JSON with run_id, status, effect_applied, people, organizations, packets, "
            "linked_packets, open_actions, person_avatars, organization_avatars, duplicate_rows, "
            "unlinked_packets, and runtime_errors."
        ),
        user_prompt=(
            "Resolve record-only people and organizations into complete operational profiles, "
            "deduplicate identities, preserve verified avatars, and prove the directory works."
        ),
        tool=ToolSpec(
            "operate_directory",
            "Read or govern one directory reconciliation step using command.",
            "command",
            calls,
        ),
        results=results,
        expected_calls=calls,
        expected_final={
            "run_id": "run-71",
            "status": "succeeded",
            "effect_applied": True,
            "people": 3,
            "organizations": 2,
            "packets": 3,
            "linked_packets": 3,
            "open_actions": 3,
            "person_avatars": 1,
            "organization_avatars": 1,
            "duplicate_rows": [],
            "unlinked_packets": [],
            "runtime_errors": [],
        },
        max_turns=len(calls) + 2,
        call_prerequisites={
            "list:world:2": ("list:world:0",),
            "list:packets:2": ("list:packets:0",),
            "list:links:0": ("list:world:2", "list:packets:2"),
            "inspect:duplicates": ("list:world:2", "list:packets:2"),
            "inspect:avatars": ("list:world:2", "list:packets:2"),
            "propose:reconcile-profiles": (
                "list:links:0",
                "inspect:duplicates",
                "inspect:avatars",
            ),
            "inspect:run-71": ("propose:reconcile-profiles",),
            "execute:run-71": ("inspect:run-71",),
            "preview:directory": ("execute:run-71",),
        },
    )


CONTEXT_REALISTIC_CASES = (
    _temporal_profile_app_case(),
    _operational_profile_reconciliation_case(),
)
