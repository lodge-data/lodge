"""A package the source imports but never declares is named on the write.

The motivating case is real: an external agent added lucide-react icons to five
components without declaring the package, saved without a finding, and the
person found out only when the build failed with five errors.
"""

from __future__ import annotations

from backend.modules.app_workspaces.dependency_findings import dependency_findings
from backend.modules.app_workspaces.static_analysis import analyze_sources

REACT = {"react": "19.2.5", "react-dom": "19.2.5"}


def _undeclared(sources: dict[str, str], dependencies: dict[str, str]) -> dict[str, str]:
    return {
        finding.message.split("'")[1]: finding.path
        for finding in dependency_findings(sources, dependencies)
    }


def test_names_an_undeclared_icon_package_once_at_its_first_file() -> None:
    icon_import = "import {\n  Building2,\n  Mail,\n} from 'lucide-react';\n"
    sources = {
        "src/components/Accounts.tsx": icon_import + "export const A = () => <Building2 />;\n",
        "src/components/Contacts.tsx": icon_import + "export const C = () => <Mail />;\n",
    }

    findings = dependency_findings(sources, REACT)

    assert [(f.kind, f.path) for f in findings] == [
        ("dependency_undeclared", "src/components/Accounts.tsx")
    ]
    assert "build will fail" in findings[0].message


def test_declared_packages_and_lodge_modules_need_nothing() -> None:
    sources = {
        "src/main.tsx": (
            'import { createRoot } from "react-dom/client";\n'
            'import { listEntities } from "@lodge/sdk";\n'
            'import { Map } from "@lodge/maps";\n'
            'import { EmbeddedNetworkPane } from "@lodge/network";\n'
            'import { BarChart } from "recharts";\n'
            "import App from './App';\n"
        ),
        "src/App.tsx": "export default () => <main />;\n",
    }

    assert _undeclared(sources, {**REACT, "recharts": "2.15.0"}) == {}


def test_jsx_and_lodge_components_need_react() -> None:
    sources = {"src/Map.ts": 'export { EmbeddedNetworkPane } from "@lodge/network";\n'}
    assert _undeclared(sources, {}) == {"react": "src/Map.ts"}

    assert _undeclared({"src/App.tsx": "export default () => <main />;\n"}, {}) == {
        "react": "src/App.tsx"
    }


def test_scoped_subpath_side_effect_and_dynamic_imports_are_covered() -> None:
    sources = {
        "src/a.ts": (
            'import "@fontsource/inter/400.css";\n'
            'const d = await import("date-fns/format");\n'
            'export * from "zod";\n'
        )
    }

    assert _undeclared(sources, REACT) == {
        "@fontsource/inter": "src/a.ts",
        "date-fns": "src/a.ts",
        "zod": "src/a.ts",
    }


def test_type_only_imports_relative_paths_and_urls_are_ignored() -> None:
    sources = {
        "src/types.ts": (
            'import type { Feature } from "geojson";\n'
            'export type { Point } from "geojson";\n'
            'import type * as Schema from "json-schema";\n'
            'import { helper } from "./helper";\n'
            'import { x } from "../lib/x";\n'
            'import "https://fonts.googleapis.com/css2";\n'
            'export type Mode = "from" | "import";\n'
        )
    }

    assert _undeclared(sources, REACT) == {}


def test_a_blank_version_counts_as_undeclared() -> None:
    sources = {"src/a.ts": 'import { z } from "zod";\n'}

    assert _undeclared(sources, {"zod": "  "}) == {"zod": "src/a.ts"}


def test_analyze_sources_puts_dependency_findings_before_style_findings() -> None:
    sources = {
        "src/main.tsx": "import App from './App';\n",
        "src/App.tsx": (
            "import { Mail } from 'lucide-react';\n"
            'export default () => <main className="missing-class"><Mail /></main>;\n'
        ),
    }

    kinds = [finding.kind for finding in analyze_sources(sources, REACT)]

    assert "dependency_undeclared" in kinds
    assert kinds.index("dependency_undeclared") < kinds.index("class_not_styled")


def test_prose_that_reads_like_an_import_is_not_one() -> None:
    sources = {
        "src/Sources.tsx": (
            'import { Mail } from "lucide-react";\n'
            "export default () => (\n"
            "  <p>\n"
            "    Imported from \"HubSpot\" and exported from 'Salesforce'\n"
            "  </p>\n"
            ");\n"
        )
    }

    assert _undeclared(sources, REACT) == {"lucide-react": "src/Sources.tsx"}


def test_a_type_alias_does_not_swallow_the_import_after_it() -> None:
    sources = {
        "src/a.ts": (
            "export type Row = {\n  id: string\n}\n"
            'import { z } from "zod"\n'
            "export const schema = z.object({})\n"
        )
    }

    assert _undeclared(sources, REACT) == {"zod": "src/a.ts"}
