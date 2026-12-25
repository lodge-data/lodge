# Lodge UI design system: tokens and primitives

Status: adopted (Oct 2026). Tokens and primitives, the Library, and
the access admin pages are built on them. The ranked list at the
end is what remains.

## Goal

The Drive-style Library on the access release is the reference feel: solid
tonal row fills, round icon actions that appear on hover, a pill search, filter
chips, a selection bar that replaces the chips, a details panel, and grouped
menus. This spec turns that feel into a small set of design tokens and about a
dozen primitives in `frontend/src/components/ui`. Surfaces adopt them one
PR-sized slice at a time. Nothing is rewritten in one pass, and no slice
changes behavior.

## Audit (origin/main de3cbbc70, 853 non-test `.tsx` files)

| Pattern | What exists today | One-off count |
| --- | --- | --- |
| Row hover | `hover:bg-accent*` in 120 files, `hover:bg-muted*` in 76, translucent values (`/40`, `/50`, `/70`) mixed freely | about 200 distinct hover strings |
| Row selected | `bg-primary/N` in 59 files with N from 5 to 20, `bg-accent` in 12, card-on-muted with ring in admin | no shared selected state, and `aria-selected` in only 7 files |
| Hover-revealed actions | `group-hover:opacity-100/flex` in 15 files | 15 local versions |
| Row menu (⋮) | dots trigger in 2 files, `DropdownMenu` in 13, hand-rolled `role="menu"` in 4 | most lists have no row menu |
| Tables and lists | native `<table>` in 74 files (16 admin pages), `role="grid"/"listbox"` in 4 | 83 local `*Row` components |
| Toolbars | 3 local `*Toolbar`, many ad hoc flex rows | no primitive |
| Search | `IconSearch` in 20 files, Search/Filter placeholders in 22, heights from 28 to 40 px, radius `rounded`, `rounded-md` or `rounded-full` | 13 local search components |
| Filter and toggle chips | `aria-pressed` in 29 files, 13 local `*Chip`, 12 local `*Pill` | no primitive (Badge has 20 importers) |
| Side panels | `<aside>` in 25 files, 22 local `*Inspector`, 50 local `*Panel` | widths 256 to 384 px, no shared header or close |
| Empty states | 6 local `EmptyState`, `border-dashed` in 74 files, "No ... yet" copy in 84 | 80+ one-offs |
| Loading | `animate-spin` in 161 files, `animate-pulse` in 29, `Skeleton` imported by 26 | skeleton row shapes rebuilt per surface |
| Dialogs | `Dialog` in 82 files, `AlertDialog` in 1, `window.confirm/prompt` in 4 | confirm flows vary |
| Tabs | `role="tablist"` in 3 files, `border-b-2` underline in 8 | no Tabs primitive in `components/ui` |
| Form fields | `<label>` in 181 files, native `<select>` in 171, `Input` in 111, 50 local `*Field`, 73 local `*Section` | label size 10 to 13 px |
| Section labels | `uppercase tracking-*` in 154 files | the opposite of the Drive feel |
| Type | arbitrary `text-[Npx]` in 371 files (1389 uses) | no type scale tokens |
| Focus | `focus-visible:ring-2` in 65 files, `ring-[3px]` in 8, many controls without a visible ring | no shared ring |
| Tooltips | `LightweightTooltip`/`Tooltip` in 83 files. The Library still uses `title=`, which AGENTS.md does not accept | |

`components/ui` today: `button`, `input`, `badge`, `card`, `dialog`,
`alert-dialog`, `dropdown-menu`, `context-menu`, `hover-card`, `tooltip`,
`lightweight-tooltip`, `compact-icon-button`, `disclosure`, `skeleton`,
`separator`, `slider`, `resize-handle`, `multi-select-*`, `file-tree`, toasts.
These are Radix/shadcn wrappers. They give behavior, but no list, toolbar,
search, chip, panel, header, section, field, empty state or skeleton pattern.
That gap is why every surface rebuilt its own.

The access admin pages on `feat/access-admin-ui` already have local versions
of many of these in `modules/admin/dataAccess/ui.tsx` and `styles.ts`: `Pane`,
`Detail`, `DetailHeader`, `Section`, `Field`, `Pill`, `ErrorNote`,
`EmptyState`, `AddButton`, `ListPane`, `ListItem`, `InlineRename`, `Chip`,
`ChipGroup`, `fieldClass` and `table`. Their visual language differs from the
Library: card-on-muted selection with a ring, `rounded-md`, bordered sections.
This spec promotes their structure and gives them the Library's look.

## Tokens

Tokens go in `frontend/src/index.css` under `@theme inline`, so they become
Tailwind utilities and follow light, dark and the warm tone automatically. No
existing token value changes. `--radius` stays 0.375rem, so every existing
shadcn component looks the same until its surface migrates.

### Surface fills

Solid, never translucent. Hover actions float over the row edge and must match
the row exactly, which a translucent fill cannot do.

| Token | Value | Use |
| --- | --- | --- |
| `--color-surface-hover` | `color-mix(in oklab, var(--muted) 70%, var(--background))` | row, menu item and crumb hover |
| `--color-surface-selected` | `color-mix(in oklab, var(--foreground) 6%, var(--background))` | selected row or list item |
| `--color-surface-active` | `color-mix(in oklab, var(--foreground) 9%, var(--background))` | current nav item or pressed flat control |
| `--color-surface-raised` | `color-mix(in oklab, var(--muted) 50%, var(--background))` | details panel, grid card at rest, table header |
| `--color-surface-sunken` | `color-mix(in oklab, var(--muted) 25%, var(--background))` | list pane rail |

### Selection glass

Because `--primary` is near-black ink, `border-primary bg-primary/10` renders as
a stark black box over muddy grey. Interactive selections, drag marquees, drop
targets, and active option cards use the monochrome Subtle Glass tokens and
utilities in `frontend/src/index.css` instead:

| Utility | Use |
| --- | --- |
| `selection-marquee` | Drag-select highlight boxes (Library, FileTree, Data Browser, Spreadsheet citations) |
| `selection-glass` | Selected option cards, active filter/toggle chips, focused approval/callout panels |
| `selection-tint` | Subtle inline selection highlights, pick-mode banners, active row previews |
| `selection-drop` | Drag-and-drop target highlight (`data-[drop=true]:selection-drop`) |

Active text uses `text-foreground` or `text-primary`.

### Radii by role

Implemented inside the primitives with the existing Tailwind scale, so no new
radius variables:

| Role | Class |
| --- | --- |
| Icon action, search field, pill button, segmented control, crumb | `rounded-full` |
| Filter chip, menu, input, list item in a rail | `rounded-lg` |
| Grid card, preview frame | `rounded-xl` |
| Details panel | `rounded-2xl` |
| Full-width table rows | square, separated by `border-border/60` |

### Type scale

Named sizes replace the 1389 arbitrary `text-[Npx]` uses as surfaces migrate:

| Token | Size / line height | Use |
| --- | --- | --- |
| `--text-title` | 22px / 28px | page or breadcrumb title (comfortable density only) |
| `--text-heading` | 16px / 24px | details panel title, dialog title |
| `--text-body` | 14px / 20px | row name, body text (same as `text-sm`) |
| `--text-meta` | 13px / 18px | secondary columns, chips, column headers |
| `--text-label` | 12px / 16px | field labels, section descriptions |
| `--text-caption` | 11px / 14px | pills, counts |

Section and field labels use sentence case at `font-medium`. Uppercase tracked
labels are retired as each surface migrates.

`cn()` in `lib/utils.ts` registers these six names with tailwind-merge.
Without that, tailwind-merge reads `text-meta` as a text color and drops it
whenever a color class such as `text-primary` follows it in the same `cn()`
call.

### Density

AGENTS.md requires compact workbench chrome inside split panes. The Library is
a full page. Both are served by one density value set by `DensityProvider`
(default `comfortable`), which primitives read. A prop on a primitive
overrides it.

| | compact | comfortable |
| --- | --- | --- |
| List row height | 32px | 48px |
| Icon action | 28px, 16px glyph | 36px, 20px glyph (32px inside rows) |
| Search field | 28px, `text-label` | 40px, `text-body` |
| Toolbar | 40px, title as `text-body` | 64px, title as `text-title` |
| Chip | 24px | 32px |

Workspaces inside panes (Ontology Studio, chat, editors) use `compact`.
Library, Home, admin and settings pages use `comfortable`.

### Focus

One ring everywhere: `focus-visible:ring-2 focus-visible:ring-ring`, inset on
full-width rows (`ring-inset`). A click selects without a ring. The ring
belongs to keyboard navigation, as in the Library today.

### Motion

`transition-colors duration-150` on interactive fills. Hover reveal is
instant (display toggle, no fade), so actions are never half-visible under the
pointer. Skeletons pulse with `animate-pulse`. `prefers-reduced-motion`
already disables animation globally in `index.css`. No other motion.

## Primitives

All live in `frontend/src/components/ui`, one file each, with a co-located
`*.test.tsx`. Every icon-only control requires `label` and renders the shared
`LightweightTooltip`, never `title=` alone. All user-visible defaults go
through `i18nT`.

| Primitive | File | Source of the design | What it owns | What it leaves to the caller |
| --- | --- | --- | --- | --- |
| `IconAction` | `icon-action.tsx` | Library `ActionButton`, `ROUND_BUTTON`, `BarButton` | round button, `compact`, `row` and `comfortable` sizes (density by default), neutral and danger tones, `pressed`, tooltip, focus ring, usable as a Radix `asChild` trigger, optional `rowAction` mode (stays out of tab order, stops pointer and double-click propagation) | the command |
| `ListRow`, `ListColumns`, `SortHeader`, `dataTable` | `data-list.tsx` | `LibraryListRow`, `LibraryColumns`, `LIST_COLUMNS`, admin `table` | column template prop, row fills for hover, selected, focused and drop, border, density height, sortable header with `aria-sort`, classes for native tables | the list container and its `@container` query, data, virtualization, keyboard and drag hooks (Library keeps its own) |
| `RowActions`, `RowMenu`, `RowRemoveAction` | `row-actions.tsx` | Library `QuickActions`, `RowMenu`, admin `rowRemoveClass` | hover, focus or selected reveal over the row edge with the exact row fill, a ⋮ trigger with an `onOpen` hook so the caller can select the row first, and a hover-revealed remove action for table rows | which actions appear |
| `menuKit`, `MenuRow`, `MenuHint` | `menu-kit.tsx` | `LibraryItemMenu` `menuKit` | one menu definition rendered as a dropdown or a context menu, item with icon, label, shortcut and submenu, standard width `w-60` | the items |
| `Toolbar`, `Breadcrumbs` | `toolbar.tsx` | `LibraryToolbar` | `role="toolbar"`, density height, wrap rules at narrow container widths, breadcrumb crumbs with an optional menu on the current crumb and drop-target data attributes | the controls inside |
| `SearchField` | `search-field.tsx` | Library search, admin `ListPane` filter | pill input, leading icon, clear button, density size, `aria-label` required | the query state |
| `SegmentedControl` | `segmented-control.tsx` | Library layout toggle | `radiogroup` of icon or text options with check mark, arrow-key movement | the value |
| `FilterChip`, `ToggleChip`, `ChipGroup` | `chip.tsx` | `LibraryFilters` `Chip`, admin `Chip`/`ChipGroup` | dropdown filter chip with value and clear, `aria-pressed` toggle chip, wrapped group with label | options |
| `SelectionBar`, `ListStatus` | `selection-bar.tsx` | `LibrarySelectionBar` | muted pill bar with clear, count and action slots, and the polite live status region | the actions |
| `DetailsPanel`, `DetailsSection`, `Facts`, `Fact`, `PillButton` | `details-panel.tsx` | `LibraryDetails` | raised rounded aside, header with mark, title and close, scrolling body, `dl` facts, rounded primary and secondary text buttons | content |
| `PageHeader`, `Pane`, `Detail`, `TabStrip` | `page-header.tsx`, `tab-strip.tsx` | admin `DetailHeader`, `Pane`, `Detail`, `AdminAccessControl` tabs | title (h1 or h2), meta, description and actions row, list/detail layout with a readable max width, and a `tablist` with underline indicator, roving focus, arrow keys, Home and End | tab panels |
| `Section`, `Field`, `InlineRename`, `Pill`, `ErrorNote`, `AddButton` | `section.tsx`, `field.tsx`, `inline-rename.tsx`, `pill.tsx` | admin `ui.tsx` | bounded section with header and actions, labelled field with help text and shared `fieldClass` and `inputClass`, click-to-edit text, tone pill, alert note, inline add | content |
| `NavItem` | `nav-item.tsx` | Library folder tree, chat and admin sidebars | pill row for a navigation rail with icon, label, trailing count, route-driven or explicit active state, collapsed icon-only form, compact and comfortable sizes. Hover darkens translucently because rails sit on their own tinted background | the tooltip around a collapsed item |
| `GroupLabel` | `group-label.tsx` | uppercase group labels in Home, sidebars and the admin nav | sentence-case label over a group of rows, optionally a collapsible toggle with `aria-expanded` | the group |
| `ListPane`, `ListPaneItem` | `list-pane.tsx` | admin `ListPane`/`ListItem` | left rail of a list/detail page with label, filter search, create slot, item fills from the surface tokens | items |
| `EmptyState` | `empty-state.tsx` | Library and admin `EmptyState` | `page` variant (icon disc, title, body) and `inline` variant (dashed box), optional action | copy |
| `SkeletonRows`, `SkeletonCards`, `SkeletonDetail` | `skeleton-patterns.tsx` | Library `SkeletonRows`, admin loading layout | row, card and detail skeleton shapes on top of `skeleton.tsx`, `role="status"` with a label | the label |
| `DensityProvider`, `useDensity`, `ROW_HEIGHT` | `density.tsx`, `density-context.ts` | | the density context the sized primitives read, and the row height rows and skeletons share | which density a surface uses |

### What changes

- Library rows, toolbar, chips, selection bar, details and menus render
  through the primitives. Its look stays the same, except that icon-only
  controls gain real tooltips in place of `title=`, the Jobs button and the
  upload, transfer and cleanup panel buttons become round, and the layout
  toggle moves its choice with arrow keys (only the chosen option is a tab
  stop, as in a native radio group).
- The admin access pages take the Library look: tonal selected fill in place
  of card-plus-ring, pill search, round icon actions, tonal toggle chips in
  place of black filled ones, and `rounded-xl` sections. The tab strip gains
  arrow-key movement. Remove buttons in tables gain tooltips. Layout and
  behavior are otherwise unchanged.
- `admin/dataAccess/ui.tsx` and `styles.ts`, and the release's
  `components/ui/toggle-chip.tsx` (the same chips under another name), are
  deleted in the same PR that moves their users onto the primitives. The Library's local `ActionButton`,
  `RowMenu`, `QuickActions`, `Chip`, `BarButton`, `Fact`, `EmptyState`,
  `SkeletonRows` and `menuKit` are deleted the same way. No parallel copies
  remain.

### What stays

- Radix wrappers (`button`, `input`, `dialog`, `dropdown-menu`,
  `context-menu`, `tooltip`, `skeleton`) stay as they are. Primitives compose
  them.
- `CompactIconButton` stays for dense workbench chrome until those surfaces
  migrate. A surface that moves onto `IconAction` drops its
  `CompactIconButton` uses in the same slice.
- Existing theme values, `--radius`, the warm tone, data and chart colors.
- Library behavior: virtualization, keyboard model (one tab stop, arrow keys,
  Shift+F10), drag and drop, marquee selection. These stay in Library hooks.
  The primitives are visual and accessible building blocks, not a list
  framework.

Native single-choice selects use the shared caret in `frontend/src/index.css`:
8 px from the trailing edge, with 32 px reserved for the caret and its gap.
Multi-select lists and controls with `appearance-none` retain their own
presentation. RTL places the caret on the left; forced-colors mode restores
the browser's native control.

Library marquee selection starts in empty space or a list row's metadata.
Dragging a name moves the item. Command/Ctrl or Shift adds the box's items to
the selection, and dragging to the viewport edge scrolls through virtual rows.
Folder listings load identity, access state, quality, and image previews; the
upstream lineage analysis belongs on the item's Info page.

## Adoption rules

1. A slice migrates one surface completely, deletes that surface's local
   copies, and ships alone with before and after screenshots at both
   densities it uses, in light and dark.
2. A slice never changes behavior: same commands, same keyboard model, same
   data, same routes. Existing tests pass unchanged except for selector
   updates where markup moved.
3. New UI uses the primitives. A reviewer rejects a new local row, chip,
   search, empty state or skeleton when a primitive covers it.
4. When a surface needs something a primitive cannot express, the primitive
   gains a prop in that PR with a test. A local fork is not allowed.

## Rollout

1. Tokens, primitives and tests (one PR). Done.
2. Library onto the primitives (one PR). Done.
3. Access admin pages onto the primitives (one PR). Done.
4. Ranked slices below, one PR each.

### Remaining surfaces, ranked

PostHog has no app pageview data for the last 30 days, so this ranking uses
how central each surface is to the daily workflow and how many patterns it
repeats. Sizes are the `.tsx` lines in scope on `main` after the access
release.

| Rank | Surface | Files | Lines | Patterns covered | Estimate |
| --- | --- | --- | --- | --- | --- |
| 1 | Project Home | `pages/ProjectHomePage.tsx`, `ProjectHomeEmptyApps.tsx` | 482 | page header, list rows, empty state, skeleton | S (0.5 day) |
| 2 | Chat sidebar lists | `components/layout/Sidebar.tsx`, `SidebarConversations.tsx`, `SidebarConversationPanel.tsx` | 763 | search, list rows, row menu, section labels, compact density | M (1 day) |
| 3 | Admin navigation and shell | `components/layout/AdminSidebar.tsx`, `AdminLayout.tsx` | 360 | list pane items, section labels, search | S (0.5 day) |
| 4 | Ontology Studio lists | `ontology-studio/OntologyStudioNav.tsx`, `LibrarySection.tsx`, `OverviewSection.tsx` | 1951 | compact list rows, row actions, toolbar, search, details panel, empty states | L (2 days) |
| 5 | Search results | `pages/SearchResultsPage.tsx` | 498 | toolbar, filter chips, list rows, empty state | M (1 day) |
| 6 | Project members and app access | `ProjectMembersPage.tsx`, `ProjectAppsAccessPage.tsx` | 890 | data list, row menu, page header, fields | M (1 day) |
| 7 | Notifications | `modules/notifications/*` | 1335 | list rows, toggle chips, fields, empty state | M (1 day) |
| 8 | Workspace hub, transforms, connections, models lists | `WorkspaceHubPage.tsx`, `ProjectTransformsListPage.tsx`, `ProjectConnectionsPage.tsx`, `ProjectModelsPage.tsx` | 933 | data list, toolbar, empty and loading states | M (1.5 days) |
| 9 | Local copies of the new primitives | `IconAction` in `AdminAssetHealth.tsx`, `AdminAssetHealthExceptions.tsx`, `AdminModelCompute.tsx`, `AdminQualityRuleStatus.tsx`, `adminProjectPresentation.tsx` and `branches/BranchReviewDetails.tsx`, the list/grid toggle in `workspace/ViewModeToggle.tsx`, and the tab strips in `asset-info/AssetInfoTabs.tsx` and `network-analysis/EntityInspectorTabs.tsx` | 9 local components | icon action, segmented control, tab strip | M (1 day) |
| 10 | Other admin pages with tables | 17 table pages in `modules/admin` (49k lines in the module) | varies | data list, page header, section, field | L, in 4 to 5 slices of 3 to 4 pages |
| 11 | Workspace inspectors | 23 local `*Inspector`, 28 `<aside>` sites | varies | details panel, facts, sections | L, one slice per workspace kind |

### Access editor suggestions

Access control editors suggest project schema properties, record types,
relationships, and declared enum values. The combobox supports text filtering,
arrow keys, Enter, Escape, and manual names for fields not yet in the schema.
Suggestions read schema metadata through the current project and tenant boundary;
they do not enumerate private record values. Source search loads matching names
on focus and as the query changes, keeps pagination, and discards stale responses.

Workspace links begin with the chat pane collapsed and the workspace at full
width while tabs restore. Only an explicit chat opening switches to the split
layout. Replacing a workspace link with its conversation URL preserves this
closed-chat intent through reloads; switching to another chat clears it.
Workflow connector completion, streaming, and connector-specific schedule
triggers point to their matching ingestion step. Unscoped manual triggers point
to every independent root.

### Workspace opening and start conditions

Explicit workspace links activate their requested tab in the same update as the restored conversation. A reload or a bare project link resumes the workbench as it was left: the split, page tabs, and selected tab are decided from the restored conversation before the panes mount, so the first paint is the final layout. The selected tab is the one last chosen in that browser tab (a page tab such as Library, or the conversation's active workspace tab); with no tabs to restore, the workbench opens on the Library. Every load opens the workspace across the full pane with the chat closed, including page links such as the Library or Connections; only a new-chat link (`new=1`) opens on the chat. A link to a conversation that no longer exists for the person (deleted, or someone else's) drops it and resumes their latest chat, keeping any page or workspace the link asked for. Loading keeps the Library tab strip in place, preserves mounted editors, and does not show the launcher between screens. Redirects from tables, documents and videos replace their temporary tab in its existing slot; late responses from another conversation do not change the current route or reopen chat.

Each pipeline start condition is its own "Starts when" block, with one outgoing line per step it starts, so two conditions that start the same steps are still moved and rewired separately. The block describes its condition in plain words ("Every day at 9:00 AM", "When Court Metrics gets new data") and shows On, Off, or Paused. Paused means the condition is on but the pipeline's automatic starts are paused. "Add start condition" in the canvas menus opens a new daily schedule with no steps chosen; it is saved only once at least one step is picked. A condition always starts at least one step: an empty scope runs the whole pipeline, so the modal refuses to save one and the canvas refuses to remove its last line, pointing to "Remove start condition" instead. A stored empty scope is drawn as starting every root, matching what it runs. A webhook that has received calls cannot be removed or changed to another kind, because its deliveries are the record of the runs they started; it can be turned off.

Pipeline steps and start conditions open in centered modals built from `pipelines/inspectors/Inspector.tsx`. Every step modal leads with the same summary (status, what it uses, what it produces) and ends with `StepModalFooter`: pause and delete in the left menu, Close, a Save button only while there are unsaved changes, and Run. A start condition's modal chooses between running by hand, a schedule (an interval or a calendar time), or an outside system, with the schedule picker inline, and picks the steps it starts with checkboxes. The canvas block and the modal take their wording from `pipelines/startConditions/startConditionCopy.ts`.
