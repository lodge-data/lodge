"""Unit tests for deterministic app workspace performance findings."""

from __future__ import annotations

from backend.modules.app_workspaces.performance_findings import performance_findings


def test_flags_unconditional_refresh_data_on_mount() -> None:
    files = {
        "src/App.tsx": (
            "import { useEffect } from 'react';\n"
            "import { refreshData, listEntities } from '@lodge/sdk';\n"
            "export function App() {\n"
            "  useEffect(() => {\n"
            "    void refreshData().then(() => listEntities({ view: 'summary' }));\n"
            "  }, []);\n"
            "  return <div />;\n"
            "}\n"
        ),
    }
    kinds = {finding.kind for finding in performance_findings(files)}
    assert "refresh_on_mount" in kinds


def test_allows_refresh_data_in_poll_timer_or_guarded_reload() -> None:
    files = {
        "src/hooks/useData.ts": (
            "import { useEffect } from 'react';\n"
            "import { refreshData, listEntities } from '@lodge/sdk';\n"
            "export function useData() {\n"
            "  const reload = async (force = false) => {\n"
            "    if (force) await refreshData();\n"
            "    return listEntities({ view: 'summary' });\n"
            "  };\n"
            "  useEffect(() => {\n"
            "    void reload(false);\n"
            "    const id = window.setInterval(() => { void refreshData(); }, 60_000);\n"
            "    return () => window.clearInterval(id);\n"
            "  }, []);\n"
            "}\n"
        ),
    }
    assert performance_findings(files) == []


def test_flags_full_entities_without_fields_and_allows_explicit_fields() -> None:
    bad = {
        "src/load.ts": (
            "import { listEntities } from '@lodge/sdk';\n"
            "export const load = () => listEntities("
            "{ entityType: 'post', view: 'full', limit: 200 });\n"
        ),
    }
    good = {
        "src/load.ts": (
            "import { listEntities } from '@lodge/sdk';\n"
            "export const load = () => listEntities({\n"
            "  entityType: 'post', view: 'full', fields: ['title', 'views'], limit: 200,\n"
            "});\n"
        ),
    }
    assert [f.kind for f in performance_findings(bad)] == ["full_entities_without_fields"]
    assert performance_findings(good) == []


def test_flags_overbroad_operational_fetch_only_for_unused_sections() -> None:
    unused = {
        "src/load.ts": (
            "import { listOperationalObjects } from '@lodge/sdk';\n"
            "export const load = () => listOperationalObjects("
            "{ entityType: 'task', limit: 100 });\n"
        ),
        "src/App.tsx": "export const App = ({ items }: any) => <div>{items.length}</div>;\n",
    }
    findings = performance_findings(unused)
    assert len(findings) == 1
    assert findings[0].kind == "overbroad_operational_fetch"
    assert "includeRelated: false" in findings[0].message
    assert "includeTypeCounts: false" in findings[0].message
    assert "includeLatestRun: false" in findings[0].message

    opted_out = {
        "src/load.ts": (
            "import { listOperationalObjects } from '@lodge/sdk';\n"
            "export const load = () => listOperationalObjects({\n"
            "  entityType: 'task',\n"
            "  includeRelated: false,\n"
            "  includeTypeCounts: false,\n"
            "  includeLatestRun: false,\n"
            "});\n"
        ),
    }
    assert performance_findings(opted_out) == []

    uses_sections = {
        "src/load.ts": (
            "import { listOperationalObjects } from '@lodge/sdk';\n"
            "export const load = () => listOperationalObjects({ entityType: 'task' });\n"
        ),
        "src/View.tsx": (
            "export const View = ({ page }: any) => (\n"
            "  <div>{page.objectTypes.length}{page.items[0].related_entities.length}"
            "{page.items[0].latest_operation?.status}</div>\n"
            ");\n"
        ),
    }
    assert performance_findings(uses_sections) == []


def test_flags_per_row_sdk_read_fanout() -> None:
    bad = {
        "src/load.ts": (
            "import { getEntity } from '@lodge/sdk';\n"
            "export const hydrate = (ids: string[]) => "
            "Promise.all(ids.map(async (id) => getEntity(id)));\n"
        ),
    }
    assert [f.kind for f in performance_findings(bad)] == ["per_row_sdk_read"]


def test_flags_a_save_that_waits_for_the_app_to_reload() -> None:
    def kinds(body: str) -> list[str]:
        source = "import { applyOperation, refreshData } from '@lodge/sdk';\n" + body
        return [finding.kind for finding in performance_findings({"src/Board.tsx": source})]

    waits = "async function save() { await applyOperation('move', {}); await refreshData(); }\n"
    background = "async function save() { await applyOperation('move', {}); void reload(); }\n"
    reload_button = "async function reload() { await refreshData(); }\n"

    assert kinds(waits) == ["write_waits_for_reload"]
    assert kinds(background + reload_button) == []
