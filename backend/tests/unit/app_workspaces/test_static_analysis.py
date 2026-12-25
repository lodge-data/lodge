"""The defects a clean build cannot report.

The motivating case is real: a shipped app whose stylesheet defined
``.record-row`` while the markup rendered ``className="entity-row"``. esbuild
compiled it without a warning, the preview threw nothing, every status the
agent could see said "ready", and every row rendered as an unstyled button.
"""

from __future__ import annotations

from backend.modules.app_workspaces.static_analysis import (
    MAX_REASONABLE_LINE_CHARS,
    analyze_sources,
)

ENTRY = "import App from './App';\nimport './styles.css';\n"
DEPENDENCIES = {"react": "19.2.5", "react-dom": "19.2.5"}


def _kinds(sources: dict[str, str]) -> set[str]:
    return {finding.kind for finding in analyze_sources(sources, DEPENDENCIES)}


def _find(sources: dict[str, str], kind: str):
    return [finding for finding in analyze_sources(sources, DEPENDENCIES) if finding.kind == kind]


def test_catches_the_production_class_name_mismatch() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            "export default function App() {\n"
            '  return <div className="entity-table">\n'
            '    <div className="table-head" />\n'
            "    <button className={active ? 'entity-row selected' : 'entity-row'} />\n"
            "  </div>;\n"
            "}\n"
        ),
        "src/styles.css": (
            ".table-head,.record-row{display:grid;grid-template-columns:1fr .65fr}\n"
            ".record-row span{display:flex}\n"
        ),
    }

    unstyled = _find(sources, "class_not_styled")
    assert len(unstyled) == 1
    message = unstyled[0].message
    for name in ("entity-row", "entity-table", "selected"):
        assert name in message
    # table-head does have a rule, so it must not be reported.
    assert "table-head" not in message

    orphaned = _find(sources, "css_rule_unused")
    assert len(orphaned) == 1
    assert "record-row" in orphaned[0].message


def test_ternary_and_multi_class_attributes_are_both_read() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            "export default function App() {\n"
            '  return <div className="alpha beta">\n'
            "    <span className={on ? 'gamma' : \"delta\"} />\n"
            "  </div>;\n"
            "}\n"
        ),
        "src/styles.css": ".alpha{color:red}\n",
    }

    message = _find(sources, "class_not_styled")[0].message
    for name in ("beta", "gamma", "delta"):
        assert name in message
    assert "alpha" not in message


def test_only_class_helper_arguments_are_read_as_class_names() -> None:
    """A variant passed to the app's own helper is not a class; a class package's is."""

    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            'import { cva } from "class-variance-authority";\n'
            'import { twMerge as merge } from "tailwind-merge";\n'
            'const card = cva("card-shell");\n'
            "export default function App() {\n"
            "  return <div className={merge('merged-box', buttonClass('primary'))}>\n"
            "    <span className={card()} />\n"
            "  </div>;\n"
            "}\n"
        ),
        "src/styles.css": ".card-shell{display:block}\n",
    }

    message = _find(sources, "class_not_styled")[0].message
    assert "merged-box" in message
    assert "primary" not in message


def test_a_parenthesis_inside_a_class_string_is_not_a_call() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            "export default function App() {\n"
            "  return <div className={cn('odd-(name', 'after-paren')} />;\n"
            "}\n"
        ),
        "src/styles.css": ".odd-\\(name{display:block}\n",
    }

    message = _find(sources, "class_not_styled")[0].message
    assert "after-paren" in message


def test_dynamic_class_names_are_not_reported() -> None:
    """An interpolated name is legitimate and unknowable statically."""

    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            "export default function App() {\n  return <div className={`tone-${level}`} />;\n}\n"
        ),
        "src/styles.css": ".tone-high{color:red}\n",
    }

    assert "class_not_styled" not in _kinds(sources)


def test_at_rules_are_not_mistaken_for_selectors() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": 'export default () => <div className="panel" />;\n',
        "src/styles.css": (
            "@media (max-width:850px){.panel{display:block}}\n/* .commented-out{color:red} */\n"
        ),
    }

    assert "class_not_styled" not in _kinds(sources)
    assert "css_rule_unused" not in _kinds(sources)


def test_flags_a_stylesheet_nothing_imports() -> None:
    """An unimported stylesheet is never bundled, so none of it applies."""

    sources = {
        "src/main.tsx": "import App from './App';\n",
        "src/App.tsx": 'export default () => <div className="panel" />;\n',
        "src/styles.css": ".panel{display:grid}\n",
    }

    findings = _find(sources, "stylesheet_not_imported")
    assert len(findings) == 1
    assert findings[0].path == "src/styles.css"

    imported = {**sources, "src/main.tsx": ENTRY}
    assert "stylesheet_not_imported" not in _kinds(imported)


def test_flags_a_fixed_app_palette_that_breaks_lodge_theme_inheritance() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            'export default () => <main className="bg-white text-green-900 panel" />;\n'
        ),
        "src/styles.css": (
            ":root { --background: #ffffff; }\n"
            ".panel {\n"
            "  color: white;\n"
            "  background: linear-gradient(#082f1f, rgb(20 83 45));\n"
            "  font-family: Inter, sans-serif;\n"
            "}\n"
        ),
    }

    kinds = _kinds(sources)
    assert "lodge_theme_overridden" in kinds
    assert "fixed_palette_color" in kinds
    assert "custom_gradient" in kinds
    assert "custom_font_family" in kinds
    assert "fixed_tailwind_palette" in kinds


def test_allows_lodge_semantic_tokens_and_functional_shadows() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            'export default () => <main className="bg-background text-foreground panel" />;\n'
        ),
        "src/styles.css": (
            ".panel {\n"
            "  color: var(--foreground);\n"
            "  background: color-mix(in oklch, var(--card) 96%, transparent);\n"
            "  border: 1px solid var(--border);\n"
            "  box-shadow: inset 3px 0 var(--foreground);\n"
            "  font-family: var(--font-geist-sans);\n"
            "}\n"
        ),
    }

    assert not _kinds(sources) & {
        "lodge_theme_overridden",
        "fixed_palette_color",
        "custom_gradient",
        "custom_font_family",
        "fixed_tailwind_palette",
    }


def test_flags_an_import_that_cannot_resolve() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            "import { Card } from './components/Card';\n"
            "import { helper } from './lib/helper';\n"
            "export default () => <Card />;\n"
        ),
        "src/components/Card.tsx": "export const Card = () => null;\n",
        "src/styles.css": "",
    }

    findings = _find(sources, "import_unresolved")
    assert len(findings) == 1
    assert "./lib/helper" in findings[0].message


def test_resolves_extensionless_and_index_imports() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            "import { Entity } from './types';\n"
            "import { Panel } from './components';\n"
            "export default () => <Panel />;\n"
        ),
        "src/types.ts": "export type Entity = { id: string };\n",
        "src/components/index.tsx": "export const Panel = () => null;\n",
        "src/styles.css": "",
    }

    assert "import_unresolved" not in _kinds(sources)


def test_flags_a_file_collapsed_onto_one_line() -> None:
    findings = analyze_sources(
        {
            "src/main.tsx": (
                'import { StrictMode } from "react"; import { createRoot } '
                'from "react-dom/client"; import { App } from "./App"; '
                'createRoot(document.getElementById("root")!)'
                ".render(<StrictMode><App /></StrictMode>);"
            ),
        },
        DEPENDENCIES,
    )
    assert any(
        finding.kind == "source_minified" and finding.path == "src/main.tsx" for finding in findings
    )


def test_short_single_line_files_are_not_flagged() -> None:
    findings = analyze_sources({"src/flag.ts": "export const FLAG = true;"}, DEPENDENCIES)
    assert not any(finding.kind == "source_minified" for finding in findings)


def test_flags_minified_source() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": 'export default () => <div className="panel" />;\n',
        "src/styles.css": ".panel{display:grid}"
        + "".join(f".filler{index}{{color:#fff}}" for index in range(MAX_REASONABLE_LINE_CHARS)),
    }

    findings = _find(sources, "source_minified")
    assert len(findings) == 1
    assert findings[0].path == "src/styles.css"


def test_flags_a_nontrivial_app_left_entirely_in_app_tsx() -> None:
    repeated_rows = "\n".join(
        f'      <button className="row">Record {index}</button>' for index in range(12)
    )
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            "export default function App() {\n"
            "  return (\n"
            '    <main className="layout">\n'
            f"{repeated_rows}\n"
            "    </main>\n"
            "  );\n"
            "}\n"
        ),
        "src/styles.css": ".layout,.row { display: grid; }\n",
    }

    findings = _find(sources, "app_not_componentized")
    assert len(findings) == 1
    assert findings[0].path == "src/App.tsx"


def test_flags_collapsed_and_oversized_source() -> None:
    collapsed = "const values = [" + ",".join(f"'{index}'" for index in range(300)) + "];\n"
    oversized = "\n".join(f"export const value{index} = {index};" for index in range(301))
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": "export default () => <main />;\n",
        "src/lib/collapsed.ts": collapsed,
        "src/lib/oversized.ts": oversized,
        "src/styles.css": "",
    }

    assert _find(sources, "source_collapsed")[0].path == "src/lib/collapsed.ts"
    assert _find(sources, "source_file_too_large")[0].path == "src/lib/oversized.ts"


def test_flags_a_missing_react_entrypoint() -> None:
    findings = _find({"src/App.tsx": "export default () => <main />;\n"}, "entrypoint_missing")

    assert len(findings) == 1
    assert findings[0].path == "src/main.tsx"


def test_a_correct_tree_reports_nothing() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            "import { Row } from './components/Row';\n"
            "\n"
            "export default function App() {\n"
            '  return <main className="layout">\n'
            "    <Row />\n"
            "  </main>;\n"
            "}\n"
        ),
        "src/components/Row.tsx": (
            'export function Row() {\n  return <div className="row" />;\n}\n'
        ),
        "src/styles.css": (".layout {\n  display: grid;\n}\n\n.row {\n  display: flex;\n}\n"),
    }

    assert analyze_sources(sources, DEPENDENCIES) == []


def test_tailwind_utilities_are_treated_as_generated_styles() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            "export default function App() {\n"
            '  return <main className="flex min-h-screen bg-background p-3 text-foreground">\n'
            '    <button className="border border-border hover:bg-muted/50" />\n'
            "  </main>;\n"
            "}\n"
        ),
        "src/styles.css": "",
    }

    assert "class_not_styled" not in _kinds(sources)


def test_tailwind_v4_utility_families_are_recognized() -> None:
    """Every name here compiles in the app's Tailwind; none may read as unstyled."""

    utilities = (
        "size-4 size-3.5 size-full inset-x-0 inset-y-0 divide-x divide-y-2 gap-x-2 gap-y-1.5 "
        "scroll-m-2 scroll-mt-4 -mt-2 w-1/2 bg-primary/50 text-sm/6 text-muted-foreground "
        "border-b-2 rounded-md shadow-sm cursor-pointer font-medium tracking-tight "
        "group/row group-hover/row:bg-muted md:hover:bg-accent dark:border-border "
        "data-[state=open]:flex bg-[url(a:b)] grid-cols-[minmax(0,1fr)_auto] mt-2! "
        "[mask-type:luminance] ring-ring size-(--avatar)"
    )
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": f'export default () => <button className="{utilities}" />;\n',
        "src/styles.css": "",
    }

    assert _find(sources, "class_not_styled") == []


def test_custom_names_that_start_like_utilities_are_still_reported() -> None:
    """A real Tailwind root does not make an arbitrary suffix a utility."""

    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            'export default () => <div className="tab-panel row-header block-title '
            'text-fancy size-huge" />;\n'
        ),
        "src/styles.css": ".present{color:red}\n",
    }

    message = _find(sources, "class_not_styled")[0].message
    for name in ("tab-panel", "row-header", "block-title", "text-fancy", "size-huge"):
        assert name in message


def test_compared_literals_and_lookup_keys_are_not_class_names() -> None:
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": (
            "export default function App() {\n"
            "  return <div>\n"
            "    <span className={item === 'approved' ? 'is-on' : 'is-off'} />\n"
            "    <span className={'pending' !== state ? 'is-on' : 'is-off'} />\n"
            "    <span className={cn(kind == \"draft\" && 'is-saved')} />\n"
            "    <span className={tones['warning']} />\n"
            "  </div>;\n"
            "}\n"
        ),
        "src/styles.css": ".present{color:red}\n",
    }

    message = _find(sources, "class_not_styled")[0].message
    for name in ("is-on", "is-off", "is-saved"):
        assert name in message
    for operand in ("approved", "pending", "draft", "warning"):
        assert operand not in message


def test_enumerated_names_are_capped() -> None:
    many = " ".join(f"missing-{index}" for index in range(40))
    sources = {
        "src/main.tsx": ENTRY,
        "src/App.tsx": f'export default () => <div className="{many}" />;\n',
        "src/styles.css": ".present{color:red}\n",
    }

    message = _find(sources, "class_not_styled")[0].message
    assert "and 28 more" in message
