"""The patch formats and source conventions shown to the model.

The tool advertised ``action=apply_patch`` long before it described the format,
so the model had to guess a grammar and fell back to whole-file rewrites when
its guess failed. The formats below are the ones implemented by
``backend.modules.app_workspaces.source_patch`` and are carried in the tool
schema so they are always in context at the moment the model writes a patch.
The same text reaches external agents through ``docs/api/coding-agent-prompt.md``
and the MCP ``get_lodge_instructions`` tool, so both kinds of agent write
patches the same way.
"""

from __future__ import annotations

from backend.models.workspaces.app_contracts import UNIFIED_DIFF_EXAMPLE

APP_THEME_DEFAULT_GUIDANCE = (
    "Start every app workspace from the active Semantic Lodge tenant theme: inherit Lodge "
    "typography and prefer semantic tokens or utilities for colors and surfaces. Treat that "
    "as the visual baseline, not a rigid constraint. A deliberate custom direction is valid "
    "when the requested product or content benefits from it; keep it coherent, accessible, "
    "and compatible with the surrounding workbench."
)

PATCH_FORMATS = """\
A patch is a standard unified diff (the default) or the apply_patch envelope
(the alternative). Both edit only the lines they name, and every other file and
line stays byte-for-byte.

Unified diff (default)

Write exactly what `git diff` prints. The a/ and b/ prefixes and the
`diff --git` and `index` lines are optional.

__UNIFIED_DIFF_EXAMPLE__

- `--- /dev/null` followed by `+++ b/<path>` adds a file; every hunk line is a
  `+` line.
- `--- a/<path>` followed by `+++ /dev/null` deletes a file.
- In `diff --git` output, different a/ and b/ paths (or `rename from` and
  `rename to` lines) move the file.
- Put several files in one patch, one `---`/`+++` section after another.
- Hunks are located by their context lines, not by line numbers. The `@@ -N`
  line number only chooses between identical matches.
- `\\ No newline at end of file` is honoured.

apply_patch envelope (alternative)

The envelope is a file-oriented diff wrapped in a single block:

*** Begin Patch
[ one or more file sections ]
*** End Patch

Every file section starts with exactly one header:

*** Add File: <path> - create a new file. Every following line is a `+` line.
*** Delete File: <path> - remove an existing file. Nothing follows.
*** Update File: <path> - patch an existing file in place.

An Update File header may be followed immediately by `*** Move to: <new path>`
to rename the file, then by one or more hunks. Each hunk is introduced by `@@`,
optionally followed by a hint naming the enclosing function, component, or
class. Inside a hunk every line starts with one of:

  ' ' context line (unchanged)
  '-' removed line
  '+' added line

Show 3 lines of context above and below each change. If two changes are within
3 lines of each other, write them as one hunk rather than repeating context. If
3 lines of context do not uniquely identify the region, add an `@@` hint:

@@ function TotalsPanel
 [3 lines of context]
-[old code]
+[new code]
 [3 lines of context]

When even one hint is ambiguous, stack hints to narrow the search step by step:

@@ export function Dashboard
@@ function renderRow

Write `*** End of File` as the last line of a hunk that changes the end of the
file, so the change is anchored to the tail.

A single patch may combine operations across several files:

*** Begin Patch
*** Add File: src/components/Totals.tsx
+export function Totals() {
+  return <section />;
+}
*** Update File: src/App.tsx
@@
 import { useState } from 'react';
+import { Totals } from './components/Totals';
*** Delete File: src/unused.ts
*** End Patch

An `@@` hint moves the search forward to that line, so the hunk it introduces
must sit below it in the file. Anchor an import near the top of a file with a
bare `@@` and a context line, not with a hint naming a component further down.

Rules that are enforced for both formats:
- Paths are relative and normalized; `..` and absolute paths are rejected.
- New lines are prefixed with `+` even when creating a file.
- src/main.tsx must survive every patch.
- The whole patch applies or none of it does, so a patch never half-lands.
- A blank line inside a hunk counts as an empty context line.
- Context that matches more than one place is refused as ambiguous unless an
  `@@` hint, a unified-diff line number, or `*** End of File` picks one. Add
  context lines or a hint rather than guessing.
- Context is matched leniently: trailing whitespace, indentation drift, and
  curly-versus-straight quotes will not stop a hunk from applying. Copy context
  from the file you just read rather than from memory.
""".replace("__UNIFIED_DIFF_EXAMPLE__", UNIFIED_DIFF_EXAMPLE)

SOURCE_CONVENTIONS = """\
Write source the way a careful engineer would write it in a real repository.

VISUAL DEFAULT: __APP_THEME_DEFAULT_GUIDANCE__

- Build a real project tree. Put each component in its own file under
  src/components/, shared hooks under src/hooks/, data access and formatting
  helpers under src/lib/, and shared TypeScript types under src/types.ts. A
  serious app is many small files, not three large ones. src/App.tsx should
  read as composition, not as the whole application.
- Format the code properly: one statement per line, 2-space indentation, and
  JSX broken across lines with one prop or child per line when a tag does not
  comfortably fit on one line. Never minify, never collapse a component onto a
  single line, and never chain several JSX branches onto one line to save
  space. Unreadable source is a defect even when it renders.
- Prefer a patch for every edit to an existing file. It sends only the
  lines that change, so a focused edit costs a few lines instead of the whole
  file and leaves the rest of the file's formatting untouched. Send whole
  files (files_upsert) only to create files or to rewrite one outright, and
  never resend files that are not changing.
- Split a file before it grows past roughly 300 lines, and give the new file a
  name that says what it does.
- This applies to CSS exactly as it does to TypeScript. Never write a
  stylesheet as one long line: one selector per rule, one declaration per
  line, so the next edit can be a patch instead of a rewrite.
- Tailwind CSS is built in and compiled automatically from static utility names
  anywhere in the app's TypeScript or JSX. Do not add Tailwind to package.json,
  import it, or write Tailwind directives. Prefer Lodge semantic utilities such
  as bg-background, text-foreground, bg-card, text-muted-foreground,
  border-border, and ring-ring; the preview resolves them from the operator's
  actual light/dark tone and tenant branding. Ordinary Tailwind utilities such
  as flex, grid, gap-2, p-3, and responsive or state variants work normally.
  Do not construct utility names from string fragments because only complete
  static candidates are compiled.
- An app is a native Lodge workbench surface, not a separately branded website.
  Start from Lodge by default: inherit its typography and semantic theme tokens;
  use restrained radius, thin borders, dense controls, compact toolbars,
  tables, modal dialogs for record detail, and operational copy. The host sends
  the active light/dark mode and tenant branding into the preview. Depart from
  that baseline deliberately when the product needs a distinct visual language,
  and keep the result compatible with the surrounding workbench.
- Custom apps are strictly functional work surfaces, never marketing pages. Do
  not write marketing copy, slogans, taglines, promotional claims, sales or
  upgrade prompts, testimonials, feature-showcase copy, engagement prompts, or
  decorative onboarding prose. Limit visible text to labels needed to identify
  or operate controls, orientation needed for the current task, data values,
  status, validation, error, confirmation, and instructions required to act.
  Remove filler, duplicate headings or subtitles, generic welcome copy, and
  helper or empty-state prose that does not state the missing data or required
  action.
- Apply the same test to every rendered element: it must perform an action,
  communicate data or state, support accessibility, or be necessary to identify
  or operate the surface. Never use fake icons: no emoji, Unicode glyphs, text
  characters, CSS-drawn substitutes, invented marks, or placeholder controls.
  Real icons from a declared icon package (for example lucide-react) are not
  decoration: use them on sidebar items, tabs, count tiles, kind and status
  chips, actions, and picture fallbacks, and keep each accessible name and
  tooltip accurate.
- Do not add decorative cards or panels, illustrations, hero sections, vanity
  metrics, gradients, ornamental patterns, confetti, gratuitous animation, or
  decorative badges. Every control must work as labeled; do not ship fake
  buttons, dead links, mock interactions, or sample content presented as real.
- Prefer Lodge semantic tokens over declaring `:root` theme tokens, custom fonts,
  raw hex/rgb/hsl/oklch colors, gradients, glass effects, decorative shadows,
  oversized headings, rounded card grids, or marketing-page spacing. Use `var(--background)`,
  `var(--foreground)`, `var(--card)`, `var(--muted)`, `var(--border)`, and the
  other Lodge semantic tokens as the default. Chart and status colors should use
  the supplied `--chart-*` and state tokens. A custom layout is normal; a custom
  design system should be an intentional product choice rather than an accidental
  collection of one-off styles.
- Imported CSS remains supported and is applied after generated Tailwind CSS.
  Use it for app-specific layout selectors or an explicitly requested custom
  visual direction. A custom className still needs a
  matching CSS rule or the element silently renders with browser defaults.
- Use mature browser-compatible npm libraries when they remove real rendering
  or interaction code. Flow diagrams, charts, tables, layouts, and utilities do
  not need to be rebuilt by hand: packages such as @xyflow/react, recharts, d3,
  echarts, and chart.js are supported when declared in package.json and in the
  workspace dependency map at an exact version. Do not add every example by
  default; declare only what the app imports. Node-only modules, native addons,
  and runtime URL imports cannot run in the browser preview. Declare a
  library's peers too (react, react-dom, and react-is for recharts): the
  compiler gives every package the app's declared copy of them, so the app
  and its libraries share one React. A hook error such as "Cannot read
  properties of null (reading 'useContext')" means a package carried its own
  React; declare that package's peers rather than rewriting the component.
- When the operator asks to embed, show, or add Lodge's existing ontology graph,
  network, relationship view, or map, always start with EmbeddedNetworkPane from
  @lodge/network. This is a native embed task, not a generic charting task. Do not
  call listEntities/listRelationships and draw a replacement with SVG, canvas,
  React Flow, D3, or another library. The same rule covers every map of ontology
  entities (geocoded objects, latitude/longitude properties, sites, tracks):
  use the geographic view of EmbeddedNetworkPane. External mapping libraries
  (Leaflet, Mapbox, MapLibre, Google Maps) do not build inside apps — their
  remote stylesheets and image assets are unsupported — and would rebuild what
  Lodge's map already provides (basemap, terrain, clustering, coincident-marker
  fan-out, selection, entity cards). Configure the native pane directly, for
  example `<EmbeddedNetworkPane initialView={{ graphs: [{ kind: 'ontology',
  view: 'geographic' }] }} controls={false} lockView />`. Geographic is the
  ontology source's `view`: never use `kind: 'geographic'`, nest the source under
  `{ source: ... }`, or put `view_mode` in `graphs`. The `view_mode` field is only
  for `ref.command()` on an already-mounted, unlocked pane. Configure a locked
  view entirely through `initialView`; do not send a duplicate command on mount.
  Use controls=false for canvas-only or a granular controls
  object for the exact chrome requested. Nodes and map points are drawn at one
  uniform size by default. To size them by connection count (size by
  connections / degree), pass `nodeSize="connections"`; the prop also takes
  `"uniform"`, `"pagerank"`, `"betweenness"`, and `"mention_count"`, and works
  with every control hidden. `controls={{ nodeSize: true }}` shows the viewer's
  own "Size by connections" toggle (it follows `styling` unless named), and
  `ref.command({ node_size: "connections" })` changes it after mount. An app
  styled for one mode must pass theme='light' or theme='dark' on
  EmbeddedNetworkPane; otherwise the pane
  follows the operator's Lodge theme and a light app shows a dark map frame.
  Build a bespoke renderer only when the
  operator explicitly asks for a custom visualization; in that case use
  getNetworkGraph plus the parser exported by @lodge/network.
  Put initial geographic settings beside the source in `graphs[0]`, including
  `geo_map_mode` (`points`, `clusters`, `heat`, or `regions`), `geo_region_level`
  (`auto`, `mixed`, `country`, `state`), `geo_region_entity_type` (key regions to
  entities of one type, coloured by `color_property`; a click selects the
  entity), `geo_region_counts`, `geo_show_labels`,
  `geo_show_relationships`, `geo_show_imagery`, `geo_overlays` (raster overlay
  keys: the deployment's, e.g. `"radar"`, and the project's published images, e.g.
  `"noise_contours"`), `geo_basemap_style` (a configured
  style name or null for the theme default), `geo_place_labels` (`hidden`, `quiet`,
  `normal`), `geo_place_label_size` (`small`, `normal`, `large`), and `geo_camera`
  when requested.
  The parallel `pane_states[0]` form is also accepted and takes precedence for
  duplicate settings.
- Close every governed-action loop in the app itself. A control's label must
  say what the operation actually does: do not label request_revision as Edit
  unless the app first opens the editable fields. After applyOperation resolves,
  refresh the affected data and its getEntityLifecycle result, render the
  returned current lifecycle state, and explain the next step. Entity properties
  from listEntities are not the operational lifecycle state.
- Use listOperationalObjects for queues, action-aware directories, and profiles
  that need operational lifecycle state, action counts, latest operations, or
  linked world entities. Pass includeRelated: false, includeTypeCounts: false,
  or includeLatestRun: false whenever the screen does not render those sections,
  and use listEntities({ fields }) for types that do not need lifecycle state.
  Do not rebuild that projection with one getEntity,
  getEntityOperations, or getEntityAvatar call per row.
- listEntities includes each stored avatar URL. Use view: "summary" for
  directories and pickers that do not render properties, profiles, aliases,
  sources, or context. Render avatar_url directly; never probe getEntityAvatar
  once per directory row.
- searchEntities queries indexed names and aliases across the complete visible
  ontology. Do not implement search by loading one listEntities page or by
  downloading the whole ontology into the browser.
- listEntityRelationships pages the selected entity's links and can filter at
  validAt. Do not load every project relationship to build one profile.
- getEntityTimeSeriesSnapshot resolves every visible temporal property at one
  instant. Prefer it over per-property fan-out for season/profile views.
- Identical JSON reads are coalesced and reused for up to 10 seconds inside one
  preview. SDK mutations clear that cache automatically. Call refreshData only
  inside an explicit user reload or poll timer, never on initial mount.
- Webfonts are technically supported, but Lodge-native apps must inherit the
  host font and must not import one. Only use a webfont when the operator has
  explicitly requested a non-Lodge visual direction. In that case a stylesheet
  may @import from fonts.googleapis.com, and its font files are served from
  fonts.gstatic.com. No other origin is allowed at runtime. Every package the app
  imports must be declared in package.json at an exact version, which is the
  only way to pull in code, so never write a URL import in TypeScript.
""".replace("__APP_THEME_DEFAULT_GUIDANCE__", APP_THEME_DEFAULT_GUIDANCE)


def app_patch_reference() -> str:
    """Return the patch formats and conventions as one block for the tool schema."""

    return f"{PATCH_FORMATS}\n{SOURCE_CONVENTIONS}"


__all__ = [
    "APP_THEME_DEFAULT_GUIDANCE",
    "PATCH_FORMATS",
    "SOURCE_CONVENTIONS",
    "app_patch_reference",
]
