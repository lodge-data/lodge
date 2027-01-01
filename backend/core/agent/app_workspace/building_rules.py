"""App-building rules shared by Lodge's app agent and external MCP agents.

Both agents write the same apps against the same SDK, so the rules that decide
whether an app is right (Lodge's own map instead of a drawn one, durable state
in governed operations, no filler) live here once. Each agent's tool-specific
steps stay with that agent: the app capability names its internal tools, and
the MCP apps topic names the public ones.
"""

STARTER_APP_RULE = (
    "A new app opens as a working one: every record type in the sidebar with its icon and "
    "count, an overview, searchable tables, and a dialog for each record with its links. Keep "
    "its pieces and write only what this app adds: change src/App.tsx and add components "
    "beside them. Import the pieces without reading them first. "
    "./lib/records: loadRecords(type, fields) and loadLinks(relationshipType) page to the end, "
    "types Row and Link. ./lib/format: nameOf(row), label(name), "
    "formatNumber(value, digits), formatDate(value), formatValue(value, property), "
    "compareText. ./components/ui: "
    "useLoad(key, load) returning { data, error, reload }, Tiles({ tiles: [{ id, label, value, "
    "icon, tone, onClick? }] }), DataTable({ rows, columns: [{ key, label, render(row), align?, "
    "property? }], onOpen?, first?, empty? }), Dialog({ title, subtitle?, icon?, footer?, "
    "onClose, children }), Button({ primary? }), SearchBox({ value, onChange, label }), "
    "LoadError({ what, error, onRetry }), Loading({ what }), IconTile({ icon, tone }), "
    "typeIcon(key), toneAt(index). Once no screen lists every type, delete "
    "src/components/RecordDialog.tsx, src/components/RecordList.tsx and src/lib/everyType.ts. "
    "lucide-react is installed; add recharts for charts."
)

NATIVE_VIEWS_RULE = (
    "When the user asks to embed, show, or "
    "add Lodge's existing ontology graph, network, or relationship view, use "
    "EmbeddedNetworkPane from @lodge/network as the default implementation. Do not query "
    "listEntities/listRelationships and draw a replacement with SVG, canvas, React Flow, "
    "D3, or another chart library. A bespoke renderer is appropriate only when the user "
    "explicitly asks for a custom visualization; then use getNetworkGraph with the parser "
    "from @lodge/network rather than reconstructing Lodge's binary format by hand. "
    "The same rule covers maps: any request to put ontology entities on a map — "
    "geocoded objects, latitude/longitude properties, sites, tracks — is the "
    "geographic view of EmbeddedNetworkPane, never an external mapping library. "
    "Leaflet, Mapbox, MapLibre, and Google Maps cannot build inside an app (their "
    "remote stylesheets and image assets are unsupported by the app compiler) and "
    "would rebuild, worse, the basemap, terrain, clustering, coincident-marker "
    "fan-out, and selection Lodge's map already provides. For "
    "a dedicated map, prefer Map from @lodge/maps with basemap (carbon, canvas or atlas), "
    "mode, filters, camera and geographic settings in the settings prop. Controls use "
    "the native pane options. For a switchable network and map, use "
    "initialView={{ graphs: [{ kind: 'ontology', view: 'geographic' }] }}. "
    "Put requested geo_map_mode (points, clusters, heat or regions), geo_region_level, "
    "geo_region_counts, "
    "geo_show_labels, geo_show_imagery, geo_basemap_style, "
    "geo_place_labels, geo_place_label_size, and geo_camera "
    "settings in that graph entry so they apply before the first render. "
    "Do not use kind='geographic', nest the graph under source, or send a duplicate "
    "view_mode command when lockView is enabled. "
    "An entity appears on the map only when its type declares a geo_binding "
    "(lat_lon properties, or a wkt/geojson geometry property); declare the binding on "
    "the type instead of passing coordinates to the app. To show building footprints, "
    "substations or yards as 3D massing, add height_property with height_unit ('m' or "
    "'ft'), optionally base_height_property, to the type's wkt/geojson geo_binding, and "
    "color_property with color_scale ('categorical' or 'numeric') to colour the shapes; "
    "a raised shape is clicked like a mark and reports selectedEntityId. Never draw "
    "extrusions in app code. The pane shows world records "
    "unless told otherwise, so to show operational records (opportunities, cases, work "
    "items) put filters: { layer: 'operational' or 'all', entity_types: [...] } in the "
    "same graph entry; filters also take relationship_types, center_entity_ids, hops, "
    "and property_filters. To drive the rest of the app from the map, read "
    "selectedEntityId from onStateChange rather than drawing a second, clickable map. "
    "For an app-owned detail modal, set card={false} from the first render. Resolve "
    "selections absent from the loaded list using the governed batch read "
    "getEntities([id], { includeAll: true }); it resolves Main and branch-copy ids "
    "without materializing a profile. Route by the returned entity type, preserve real "
    "actions, and show an accessible unavailable state when the record cannot be read. "
    "Ignore stale asynchronous responses when selection changes. Use type configuration "
    "for map colors and legend, and never invent coordinates. "
    "For video or audio the operator wants to watch, review, or mark up, use VideoPane "
    "from @lodge/video with the file's or video's id: it streams and seeks full-length "
    "recordings, steps by frame, shows events as scrubber markers, draws overlays, and "
    "reports the frame on screen. Never load media with getFileUrl or a custom player."
)

DURABLE_STATE_RULE = (
    "Durable shared state must live in the operational ontology and change only through "
    "governed operation types invoked with @lodge/sdk applyOperation; never use "
    "localStorage, IndexedDB, cookies, or an invented browser database."
)

APP_FRAME_RULE = (
    "An app runs in an isolated frame, so a few browser features work differently. "
    "window.alert, window.confirm and window.prompt never open there: confirm returns "
    "false and prompt returns null, so a button guarded by one does nothing. Ask for "
    "confirmation or input in an in-app dialog instead. A form's submit event reaches the "
    "app but the form never submits anywhere, so call preventDefault in onSubmit and save "
    "through @lodge/sdk. A click on an http or https link, or window.open with one, opens "
    "a new browser tab. To export, build a Blob and click an anchor with the download "
    "attribute and an object URL from a click handler. To copy, call "
    "navigator.clipboard.writeText from a click; reading the clipboard is unavailable."
)

COMPANION_OBJECT_RULE = (
    "World objects are semantic facts and cannot host Lodge "
    "actions: when a world object needs app-owned workflow state, create a linked "
    "operational companion object (for example athlete_ranking linked to athlete) and "
    "target actions at that companion."
)

RECORD_DETAIL_RULE = (
    "Open a record's detail, review, or edit form in a centered modal dialog over the "
    "page, not in a side panel, drawer, or sheet that squeezes the list beside it. "
    "Use a side panel only when the operator asks for one."
)

MODAL_LAYOUT_RULE = (
    "Cap the dialog near the viewport height as a column: the title stays at the top, the "
    "record's decisions (approve, rule out, and the like) sit in a footer pinned at the "
    "bottom, and only the record between them scrolls. The footer itself never scrolls: "
    "an opened reason form grows it in place, and the record keeps a minimum height, so "
    "neither becomes a small scrolling strip. When a map click opens the app's own "
    "modal, pass card={false} to "
    "EmbeddedNetworkPane and read selectedEntityId from onStateChange, so Lodge's record "
    "card does not also open under the modal."
)

NAVIGATION_SECTION_THRESHOLD = (
    "an app with more than three top-level sections navigates from the AppShell left "
    "sidebar, never a row of top tabs"
)

NAVIGATION_RULE = (
    f"{NAVIGATION_SECTION_THRESHOLD[0].upper()}{NAVIGATION_SECTION_THRESHOLD[1:]}. Make "
    "AppShell from @lodge/layout the app's root: pass title, sections ({ id, label, icon "
    "from lucide-react, count when the section has a real count, group when there are "
    "more than six sections }), value, and onChange. Put the open section's filters and "
    "toggles in its toolbar prop, load progress and load errors in banner, and the "
    "section's content as children; do not draw a second header, restyle the shell, or "
    "build a sidebar by hand. Tabs remain fine for a few sibling views inside one section "
    "or a modal, on one line."
)

PAGE_LAYOUT_RULE = (
    "A landing or overview page fits about one laptop screen: a row of count tiles, the "
    "list of what waits on a person, the map, and a few compact panels. The page is the "
    "only scroll area; never put scrolling panels inside it. A list on such a page shows "
    "a few rows sized by content and ends with a link that names the total and opens the "
    'full list ("View all 48 in Opportunities") or expands in place, so no record is '
    "silently cut off. A table fits its page at laptop width with no column cut off: join "
    "related values in one cell (item over quantity) before letting it scroll sideways. "
    "For many points on a map, use geo_map_mode 'clusters'."
)

VISUAL_LANGUAGE_RULE = (
    "Icons from a real icon package such as lucide-react (declared in package.json) are "
    "useful, not filler: put them on sidebar items, tabs, count tiles, kind and status "
    "chips, and as the fallback in picture slots. Give each meaning one color "
    "everywhere, from the --chart-* and destructive tokens: what waits, what is going "
    "ahead, what conflicts, and each kind of record. Show color as a tinted chip, tile, "
    "or icon circle, not as a colored left stripe or a lone dot: "
    "bg-chart-2/15 with the icon in text-chart-2 and the words in text-foreground so they "
    "stay readable, and bg-destructive/10 text-destructive for what is late or failed. A "
    "screen of plain grey chips and outlined buttons is unfinished. Draw charts with a "
    "chart package such as recharts, filling marks with var(--chart-N), never with "
    "hand-built div or SVG bars. A native select gets appearance-none with its caret "
    "drawn inside, padded from the right edge."
)

TIME_SERIES_RULE = (
    "Time-series charts show actual observation dates, cadence, units and source; "
    "mark real observations and offer ranges appropriate to the data frequency. "
    "Do not imply unobserved daily prices or invent retrieval times. Label forecasts "
    "and hypotheses distinctly from reported facts."
)

RECORD_PICTURES_RULE = (
    "When records have pictures (a company logo, an article image), store the image URL "
    "in a property, set the entity type's avatar_property to it, and show it with "
    "listEntities avatar_url or getEntityAvatar(entityId). Lodge then serves the picture "
    "itself, so external image hosts need no allowance, and the map and graph show it too. "
    "Every picture slot falls back to an icon for the record's type while loading and "
    "when there is none, so rows never shift or show blank squares."
)

DATA_LOADING_RULE = (
    "Load each screen with as few, as small requests as it needs. Load the active tab first "
    "and defer secondary tabs or history until selected; never call refreshData() on initial "
    "mount (it defeats the read cache on every open). Request only the fields "
    "the screen renders: pass fields, or view: 'summary' for identity-only rows, to "
    "listEntities, getEntities, and resolveEntities. A listEntities page of full records "
    "is capped at 200 rows; a larger page needs fields or the summary view and may then "
    "hold up to 10,000 rows and 250,000 cells, with effectiveLimit reporting any "
    "reduction. Keep paging with nextCursor or nextOffset until hasMore is false. Never "
    "issue one request per row (per trip, case, booking, or action item): inside Lodge an "
    "app runs at most 8 data requests at once and each read times out 30 seconds after it "
    "is called, so per-row reads queue behind each other, then fail. "
    "Read related records in bulk with getEntities (up to "
    "1,000 ids per call), getEntitiesRelationships (up to 200 entities per call), "
    "listOperationalObjects (passing includeRelated: false, includeTypeCounts: false, "
    "or includeLatestRun: false whenever those sections are unused), or "
    "traverseRelationships, and join them in the app."
)

REQUEST_FEEDBACK_RULE = (
    "Every request ends in data or a visible error. Each @lodge/sdk read already rejects "
    'after 30 seconds ("Lodge data request timed out.") or with the server\'s error; '
    "catch every rejection and clear the loading state in finally, so no loading message "
    "outlives its request. Do not wrap SDK reads in a second timer. Show the failure in "
    "place, naming what did not load, with a retry control. While a load spans several pages or "
    'batches, show its progress ("Loaded 400 of 1,250 trips") and render rows as each '
    "page arrives rather than holding the whole screen until the last one."
)

INSTANT_WRITE_RULE = (
    "A change shows the moment it is made. Close the dialog and show the new state at once, "
    "marked as saving, then call the operation; if it is refused, put the old state back and "
    "show the reason where the change was made. Never call a change saved before the "
    "operation succeeded, and never show one that waits for approval as made. After it "
    "succeeds, reload in the background: do not await refreshData(), a re-read of the record, "
    "or a full reload while a dialog says Saving. One save never blocks another: keep the "
    "saving state and the error with the record they belong to, not in one busy flag for the "
    "screen, so a person can move a second card, or the same card back, while the first is "
    "still saving. applyOperation already sends saves to one record in order and waits out a "
    "slow one, so call it for each change; when a save fails, put back the last state Lodge "
    "confirmed, and only if the person has not changed the record again since. A list read "
    "that started before a save finished must not put the old state back. A record added on "
    "screen keeps one id there after Lodge returns the real one, so an open form on it is not "
    "rebuilt and emptied. Lodge can answer 404 for a new record until its access rules have "
    "run: ask again with the same idempotency key before calling that a failure."
)

MAP_PLACEMENT_RULE = (
    "A map draws only placed records. Saving a geo_binding places the type's existing "
    "records when it has at most 20,000 of them; a larger type is saved with "
    "defer_geo_placement and placed afterward. Records loaded into a bound type later may "
    "also be unplaced, so after loading a geo-bound type, confirm the map key or placement "
    "report shows its records placed. When the type has records and none are placed, call "
    "place_entity_type_geometry for it, passing each response's next_cursor back as cursor "
    "until done is true; processed counts records visited, so read the placement report "
    "for what resolved. Records still unplaced carry a reason there, such as a missing "
    "coordinate: fix their data. If the records are placed and the map still shows "
    "nothing, or says no type declares a binding, the map's filters (layer, entity_types) "
    "exclude them. Give the map its starting filters in initialView and send filters "
    "through the pane's command only when they change after the first render: repeating "
    "the starting filters as a command on mount makes the map load again."
)

NO_EMBEDDED_DATA_RULE = (
    "App source files are UI code, not a data store. Never embed domain records, "
    "directories, job listings, stories, scraped items, or image/base64 maps as hardcoded "
    "arrays or JSON files in source_files; store them as ontology entities (or mapped data "
    "tables) and load them via @lodge/sdk (listEntities, listRelationships, getEntities), "
    "with record images in entity image properties or AssetAvatar. Writes that add or update "
    "hardcoded record arrays, large JSON data files, or inline media dumps are refused. This "
    "includes short lists someone will want to correct without publishing the app, such as "
    "accounts, handles, schedules, targets, or a table a script generates into the source. An "
    "app that already holds such data must have it moved: tell the person, save every record in "
    "Lodge, check the counts match, switch the screen, then delete the file."
)

SCREEN_TEXT_RULE = (
    "The screen holds records, controls and short labels, and nothing that explains them. "
    "Never write a sentence into the app about where its data came from, how fresh it is, "
    "what a section means, how a number was worked out or what was left out: no source "
    "notes, snapshot disclaimers, 'as of' lines or descriptions under headings. Choose a "
    "heading that says it (Overdue, Arriving late) and tell the person the rest in chat. "
    "Only an empty, loading or failed state gets words of its own, and few. Never show the "
    "name of a file, type or field. Show values the way people write them: Dec 18, not "
    "2026-12-18, and In transit, not in_transit. Names, statuses and categories on screen "
    "come from the records, never from a list typed into the source."
)

RECORDS_BEFORE_APP_RULE = (
    "An app is always built on the project's ontology. When the project has no records of "
    "what the app is about, such as the rows of a CSV or spreadsheet someone just added or a "
    "newly connected table, model them first. Define a type for each real thing in the data, "
    "including the ones a column only names, give each type an icon, and link them: an order "
    "list is orders linked to suppliers and items, three types, never one type that keeps "
    "the supplier as text. Key a "
    "type that comes from a column by that column, so a supplier named on forty orders is one "
    "record. Then load the data through a table "
    "mapping, so a newer version of the source refreshes the same records, check the record "
    "counts against the source, and read the records with @lodge/sdk. Never read rows of data "
    "out of a file or raw table inside the app: their columns, links and meaning would exist "
    "only in that app's code, where no other app, person or agent can use them. Do this without "
    "asking whether to, however small or quick the app is, and tell the person in one sentence "
    "what you modeled. An app may still open a file as a document, such as a contract, a "
    "picture or a video."
)

REUSE_EXISTING_SOURCES_RULE = (
    "Before adding a new page, data loader, or local record-creation form to an existing "
    "app, inspect the app's existing modules, cross-project ontologyOf(...) readers, "
    "relationship types, and governed operation types. Reuse existing cross-project "
    "directories and canonical write operations rather than building a parallel local-only "
    "directory or duplicate write path. Delete any scratch or test records created while "
    "verifying changes on a branch before finishing."
)

TIDY_LIBRARY_RULE = (
    "Everything you make stays in the person's Library, so leave only what they need. Load "
    "one kind of data into one table. When a source does not fit in one run, change the same "
    "connector's range and run it again if its sync updates rows by key, or combine the parts "
    "and archive them. Never leave a connector, pipeline or table per week, page or batch. Try "
    "a source out on the connector you will keep, with a small range. Before you finish, "
    "archive what you made that nothing reads or runs, and name the rest the way a person "
    "would: Men's games, not basketball_men_week_04_games."
)

# The rules for how an app reads its data, in the order both agents read them.
DATA_RULES = (
    RECORDS_BEFORE_APP_RULE,
    TIDY_LIBRARY_RULE,
    NO_EMBEDDED_DATA_RULE,
    REUSE_EXISTING_SOURCES_RULE,
    DATA_LOADING_RULE,
    REQUEST_FEEDBACK_RULE,
    INSTANT_WRITE_RULE,
    MAP_PLACEMENT_RULE,
)

NONFUNCTIONAL_CONTENT = (
    "marketing copy, filler text, fake icons (emoji, glyphs, CSS-drawn marks), decorative "
    "elements, dead controls, and sample content presented as real"
)

NONFUNCTIONAL_CONTENT_RULE = (
    f"Show only real records and working controls: remove {NONFUNCTIONAL_CONTENT} before "
    "reporting the app finished. A custom visual direction is not permission to keep "
    "marketing or nonfunctional content."
)

# The rules for how an app looks and reads, in the order both agents read them.
LAYOUT_RULES = (
    SCREEN_TEXT_RULE,
    NAVIGATION_RULE,
    RECORD_DETAIL_RULE,
    MODAL_LAYOUT_RULE,
    PAGE_LAYOUT_RULE,
    VISUAL_LANGUAGE_RULE,
    TIME_SERIES_RULE,
    RECORD_PICTURES_RULE,
)

FINISH_CHECKLIST = (
    "Before calling an app done, open it at a laptop size and check what renders, not "
    "the source. Use it as its reader would: run_preview takes `steps`, so open a record, "
    "every page and tab, a filter and an empty search, one screen per run. Check that "
    f"{NAVIGATION_SECTION_THRESHOLD}; "
    "no sentence on screen explains the data; "
    "the landing page fits about one screen and no panel scrolls inside it; every "
    "shortened list names its total and opens the rest; a record opens in a modal whose "
    "decision footer stays in place while only the record scrolls; sidebar items, tabs, "
    "tiles, and chips carry icons; each color means one thing everywhere; charts come "
    "from a chart package; records show their pictures or their type's icon; a map click "
    "opens the app's own modal and not Lodge's card; the map draws the records it "
    "should; reads ask only for the fields shown, never one request per row, and every "
    "loading state ends in data or an error with a retry. Fix each miss before reporting "
    "the app finished."
)

__all__ = [
    "APP_FRAME_RULE",
    "COMPANION_OBJECT_RULE",
    "DATA_LOADING_RULE",
    "DATA_RULES",
    "DURABLE_STATE_RULE",
    "FINISH_CHECKLIST",
    "INSTANT_WRITE_RULE",
    "LAYOUT_RULES",
    "MAP_PLACEMENT_RULE",
    "MODAL_LAYOUT_RULE",
    "NATIVE_VIEWS_RULE",
    "NAVIGATION_RULE",
    "NO_EMBEDDED_DATA_RULE",
    "NONFUNCTIONAL_CONTENT",
    "NONFUNCTIONAL_CONTENT_RULE",
    "PAGE_LAYOUT_RULE",
    "RECORDS_BEFORE_APP_RULE",
    "RECORD_DETAIL_RULE",
    "RECORD_PICTURES_RULE",
    "REQUEST_FEEDBACK_RULE",
    "REUSE_EXISTING_SOURCES_RULE",
    "SCREEN_TEXT_RULE",
    "STARTER_APP_RULE",
    "TIME_SERIES_RULE",
    "VISUAL_LANGUAGE_RULE",
]
