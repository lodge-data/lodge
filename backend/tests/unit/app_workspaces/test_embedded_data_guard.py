"""Guard against embedding hardcoded domain datasets and media blobs in app source_files."""

from __future__ import annotations

import json

import pytest

from backend.modules.app_workspaces.embedded_data_guard import (
    check_changed_embedded_data,
    embedded_data_findings,
)
from backend.modules.app_workspaces.static_analysis import (
    FINDINGS_GUIDANCE,
    Finding,
    analyze_sources,
    findings_guidance,
)


def _job_ts(count: int, *, padding: int = 0) -> str:
    extra = "x" * padding
    items = [
        "  {\n"
        f'    title: "Assistant Coach #{i}",\n'
        f'    organization: "Wisconsin School {i}",\n'
        f'    url: "https://example.edu/jobs/{i}",\n'
        f'    location: "Madison, WI",\n'
        f'    summary: "Coaching role {i} {extra}",\n'
        "  },"
        for i in range(count)
    ]
    return "export const opportunities = [\n" + "\n".join(items) + "\n];\n"


def test_refuses_hardcoded_domain_record_arrays_in_typescript() -> None:
    # Compact 10-item domain record array (even under 6 KB) is caught by domain-record keys.
    compact = {"src/opportunities.ts": _job_ts(10)}
    findings = embedded_data_findings(compact)
    assert [(f.kind, f.path) for f in findings] == [
        ("embedded_record_array", "src/opportunities.ts")
    ]
    with pytest.raises(ValueError, match="Embedded data in app source refused"):
        check_changed_embedded_data(None, compact)

    # Larger 5-item narrative/profile array (>= 6 KB) is also caught.
    profiles = {"src/alumniProfiles.ts": _job_ts(5, padding=1400)}
    with pytest.raises(ValueError, match="src/alumniProfiles.ts"):
        check_changed_embedded_data(None, profiles)


def test_refuses_embedded_json_data_and_picture_maps() -> None:
    pictures = {
        "src/pictures.json": json.dumps(
            {f"person-{i}": f"https://cdn.example/{i}.jpg" * 30 for i in range(25)}
        )
    }
    findings = embedded_data_findings(pictures)
    assert [(f.kind, f.path) for f in findings] == [("embedded_json_data", "src/pictures.json")]
    with pytest.raises(ValueError, match="src/pictures.json"):
        check_changed_embedded_data(None, pictures)

    # Compact JSON array of 10 domain records is also refused.
    jobs_json = {
        "src/jobs.json": json.dumps(
            [
                {
                    "title": f"Role {i}",
                    "organization": f"Org {i}",
                    "url": f"https://example.org/{i}",
                    "location": "WI",
                }
                for i in range(10)
            ]
        )
    }
    with pytest.raises(ValueError, match="src/jobs.json"):
        check_changed_embedded_data(None, jobs_json)


def test_refuses_inline_media_blob_dumps_but_allows_single_brand_asset_and_tiny_icons() -> None:
    single_asset = {
        "src/tray.ts": 'export const tray = "data:image/png;base64,' + ("A" * 60_000) + '";\n'
    }
    tiny_icons = {
        "src/icons.ts": "\n".join(
            f'export const icon{i} = "data:image/svg+xml;base64,{"A" * 400}";' for i in range(4)
        )
    }
    assert embedded_data_findings(single_asset) == []
    assert embedded_data_findings(tiny_icons) == []
    check_changed_embedded_data(None, single_asset)
    check_changed_embedded_data(None, tiny_icons)

    multi_photos = {
        "src/photos.ts": "\n".join(
            f'export const p{i} = "data:image/jpeg;base64,{"A" * 5000}";' for i in range(3)
        )
    }
    assert [(f.kind, f.path) for f in embedded_data_findings(multi_photos)] == [
        ("embedded_media_blob", "src/photos.ts")
    ]
    with pytest.raises(ValueError, match="inline media data URI"):
        check_changed_embedded_data(None, multi_photos)

    many_thumbnails = {
        "src/thumbs.ts": "\n".join(
            f'export const t{i} = "data:image/jpeg;base64,AAAA{i}";' for i in range(8)
        )
    }
    with pytest.raises(ValueError, match="src/thumbs.ts"):
        check_changed_embedded_data(None, many_thumbnails)

    huge_blob = {
        "src/hero.ts": 'export const hero = "data:image/png;base64,' + ("A" * 140_000) + '";\n'
    }
    with pytest.raises(ValueError, match="src/hero.ts"):
        check_changed_embedded_data(None, huge_blob)


def test_allows_legitimate_ui_config_arrays_and_package_json() -> None:
    sources = {
        "package.json": json.dumps({"dependencies": {"react": "19.2.5"}, "private": True}),
        "tsconfig.json": json.dumps({"compilerOptions": {"strict": True}}),
        "src/config.json": json.dumps({"defaultTab": "jobs", "pageSize": 25}),
        "src/nav.ts": (
            "export const NAV = [\n"
            + "\n".join(
                f'  {{ id: "tab-{i}", label: "Tab {i}", icon: "list", path: "/tab-{i}" }},'
                for i in range(12)
            )
            + "\n];\n"
        ),
        "src/App.tsx": (
            "import { listEntities } from '@lodge/sdk';\n"
            "export default function App() {\n"
            "  void listEntities({ entityType: 'job_posting' });\n"
            "  return <main>Jobs</main>;\n"
            "}\n"
        ),
    }
    assert embedded_data_findings(sources) == []
    check_changed_embedded_data(None, sources)


def test_allows_large_react_column_and_route_arrays_with_callbacks_and_jsx() -> None:
    columns = {
        "src/columns.tsx": (
            "export const COLUMNS = [\n"
            + "\n".join(
                "  {\n"
                f'    key: "col_{i}",\n'
                f'    label: "Column {i}",\n'
                f'    organization: "Header group {i}",\n'
                f'    summary: "{"Column helper description " * 25}",\n'
                f"    sortValue: (row: any) => row.col_{i},\n"
                f"    render: (row: any) => <span>{{row.col_{i}}}</span>,\n"
                "  },"
                for i in range(12)
            )
            + "\n];\n"
        )
    }
    assert embedded_data_findings(columns) == []
    check_changed_embedded_data(None, columns)


def test_legacy_unchanged_data_file_allows_ui_edits_and_deletion_but_blocks_appends() -> None:
    legacy = {
        "src/main.tsx": "export {};\n",
        "src/App.tsx": "export default function App() { return <main>v1</main>; }\n",
        "src/opportunitiesWisconsin.ts": _job_ts(12),
    }
    # Editing App.tsx without touching the legacy data file succeeds.
    check_changed_embedded_data(
        legacy,
        {**legacy, "src/App.tsx": "export default function App() { return <main>v2</main>; }\n"},
    )
    # Deleting the legacy data file during migration succeeds.
    check_changed_embedded_data(
        legacy,
        {
            "src/main.tsx": legacy["src/main.tsx"],
            "src/App.tsx": "export default function App() { return <main>ontology</main>; }\n",
        },
    )
    # Appending another scraped record into the legacy data file is refused.
    with pytest.raises(ValueError, match="src/opportunitiesWisconsin.ts"):
        check_changed_embedded_data(
            legacy,
            {**legacy, "src/opportunitiesWisconsin.ts": _job_ts(13)},
        )
    # Static analysis still reports the legacy file so agents know to migrate it.
    kinds = {(f.kind, f.path) for f in analyze_sources(legacy, {"react": "19.2.5"})}
    assert ("embedded_record_array", "src/opportunitiesWisconsin.ts") in kinds


def test_refuses_a_small_table_a_script_wrote_into_the_app() -> None:
    """A brand list generated from another file: 6 rows and 3 KB, under both size limits, so
    correcting one handle meant publishing the whole app again."""
    rows = [
        {"id": f"brand{i}", "label": f"Brand {i}", "perDay": 3, "channels": [{"handle": f"@b{i}"}]}
        for i in range(6)
    ]
    generated = {"src/brands.ts": f"export const BRANDS: Brand[] = {json.dumps(rows, indent=2)};\n"}
    with pytest.raises(ValueError, match="hardcoded data records"):
        check_changed_embedded_data(None, generated)

    typed = {
        "src/plans.ts": "export const PLANS = [\n"
        + "\n".join(
            f"  {{ id: 'p{i}', label: 'Plan {i}', perDay: {i}, seats: {i} }}," for i in range(6)
        )
        + "\n];\n"
    }
    check_changed_embedded_data(None, typed)


def test_hardcoded_data_is_listed_first_and_the_guidance_says_it_must_move() -> None:
    records = ",\n".join(
        f"{{ name: 'Person {n}', email: 'p{n}@example.com', role: 'Coach', city: 'Madison' }}"
        for n in range(12)
    )
    files = {
        "src/App.tsx": "export default function App() { return null; }\n",
        "src/people.ts": f"export const people = [\n{records}\n];\n",
    }
    findings = analyze_sources(files, {})
    assert findings[0].path == "src/people.ts"
    guidance = findings_guidance(findings)
    assert guidance is not None
    assert guidance.startswith("This app has data hardcoded in its source files: src/people.ts.")
    assert "must be fixed: tell the person" in guidance
    assert "Never replace the list with a shorter one" in guidance


def test_guidance_without_hardcoded_data_is_unchanged() -> None:
    finding = Finding(kind="css_rule_unused", path="src/a.css", message="unused")
    assert findings_guidance([finding]) == FINDINGS_GUIDANCE
    assert findings_guidance([]) is None
