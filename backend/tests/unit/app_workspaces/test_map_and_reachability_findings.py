"""An app that draws its own map, or keeps a previous version's files, is told so.

Both came from a real external-agent build: it plotted coordinates instead of
embedding Lodge's map, then left the old kanban components in the workspace
after switching the entry point to the new app.
"""

from __future__ import annotations

from backend.modules.app_workspaces.static_analysis import analyze_sources

ENTRY = "import App from './App';\n"
DEPENDENCIES = {"react": "19.2.5", "react-dom": "19.2.5"}


def _find(sources: dict[str, str], kind: str):
    return [finding for finding in analyze_sources(sources, DEPENDENCIES) if finding.kind == kind]


def test_an_svg_plotted_from_coordinates_without_lodges_map_is_named() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            "export default function App({ sites }) {\n"
            "  return <svg>{sites.map((s) => (\n"
            "    <circle cx={s.longitude} cy={s.latitude} r={3} />\n"
            "  ))}</svg>;\n"
            "}\n"
        ),
    }
    [finding] = _find(sources, "hand_drawn_map")
    assert finding.path == "src/App.tsx"
    assert "EmbeddedNetworkPane" in finding.message


def test_coordinates_beside_lodges_map_are_not_a_hand_drawn_map() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            "import { EmbeddedNetworkPane } from '@lodge/network';\n"
            "export default function App({ site }) {\n"
            "  return <div><EmbeddedNetworkPane />\n"
            "    <svg><text>{site.lat}, {site.lng}</text></svg></div>;\n"
            "}\n"
        ),
    }
    assert _find(sources, "hand_drawn_map") == []


def test_coordinates_shown_as_text_are_not_a_map() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            "export default function App({ site }) {\n"
            "  return <p>{site.latitude}, {site.longitude}</p>;\n"
            "}\n"
        ),
    }
    assert _find(sources, "hand_drawn_map") == []


def test_a_mapping_library_import_is_named_with_the_library() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            "import { MapContainer } from 'react-leaflet';\n"
            "import 'leaflet/dist/leaflet.css';\n"
            "export default function App() {\n"
            "  return <MapContainer />;\n"
            "}\n"
        ),
    }
    [finding] = _find(sources, "external_map_library")
    assert "react-leaflet" in finding.message


def test_modules_the_entry_point_never_reaches_are_named() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            "import { Board } from './components/Board';\n"
            "export default function App() {\n"
            "  return <Board />;\n"
            "}\n"
        ),
        "src/components/Board.tsx": "export function Board() {\n  return <div />;\n}\n",
        "src/components/KanbanColumn.tsx": (
            "export function KanbanColumn() {\n  return <div />;\n}\n"
        ),
        "src/lib/checks.test.ts": "import { check } from './checks';\n",
        "src/lib/checks.ts": "export const check = () => true;\n",
    }
    unreachable = {finding.path for finding in _find(sources, "module_unreachable")}
    assert unreachable == {"src/components/KanbanColumn.tsx", "src/lib/checks.ts"}


def test_a_tree_without_an_entry_point_reports_no_unreachable_modules() -> None:
    sources = {"src/App.tsx": "export default function App() {\n  return <div />;\n}\n"}
    assert _find(sources, "module_unreachable") == []
