"""Canonical App Workspace component and approval reference data."""

from typing import Any

COMPONENT_REFERENCE: dict[str, Any] = {
    "map_module": {
        "module": "@lodge/maps",
        "exports": ["Map"],
        "signature": (
            "<Map basemap? camera? mode? filters? settings? controls? ref? onStateChange? />"
        ),
        "note": (
            "Use for a dedicated map. Choose canvas, carbon or atlas. Pass geographic "
            "pane fields in settings, and use the network module's filters, controls, "
            "mode (points, clusters, heat, regions), camera and ref commands. "
            "The view stays geographic. Map tools float over the canvas."
        ),
    },
    "network_module": {
        "module": "@lodge/network",
        "exports": [
            "EmbeddedNetworkPane",
            "EmbeddedNetworkWorkspace",
            "parseNetworkBinaryGraphPacked",
            "parseNetworkBinaryGraph",
        ],
        "embedded_workspace": {
            "signature": "<EmbeddedNetworkPane embedId? "
            "initialView? controls? lockView? "
            "nodeSize? card? onCardLink? onStateChange? theme? "
            "className? style? ref? />",
            "initial_view": "{ graphs: [{ kind: 'ontology', "
            "view: 'geographic', "
            "geo_map_mode: 'clusters' | "
            "'points' | 'heat' | 'regions', "
            "geo_region_level: 'auto' | "
            "'mixed' | 'country' | 'state', "
            "geo_region_entity_type: string | "
            "null (key each region to the "
            "entity of this type; fills "
            "colour by color_property, click "
            "selects it), geo_region_counts: "
            "true, geo_show_labels: false, "
            "geo_show_imagery: true, "
            "geo_overlays: ['radar', "
            "'noise_contours'] (deployment or "
            "project overlay keys), "
            "geo_basemap_style: 'positron' | "
            "null, geo_place_labels: 'quiet', "
            "geo_place_label_size: 'normal', "
            "geo_camera: { longitude, "
            "latitude, zoom, pitch, bearing } "
            "}] or one "
            "relational/spatial/mapping/publication "
            "source, pane_states? } (first "
            "pane). Pane settings may be "
            "colocated on graphs[0] or "
            "supplied in pane_states[0]; "
            "pane_states[0] wins for "
            "duplicate settings. Do not wrap "
            "an entry in { source: ... }; "
            "view_mode is a command field, "
            "not an initial graph field.",
            "filters": "graphs[0].filters at mount, or ref.command({ "
            "filters }) after: { layer: 'world' (default) | "
            "'operational' | 'all', entity_types: [...], "
            "relationship_types: [...], center_entity_ids: "
            "[...], hops, min_mention_count, max_nodes, "
            "property_filters: { <property>: { kind: "
            "'multi', values } | { kind: 'range' | "
            "'daterange', min, max } } }. The default world "
            "layer leaves operational records (opportunities, "
            "cases, work items) off the graph and map; set "
            "layer to 'operational' or 'all' to show them.",
            "geo_binding": "The geographic view draws an entity only "
            "when its entity type declares a geo_binding: "
            "kind 'lat_lon' naming lat_property and "
            "lon_property, or 'wkt' / 'geojson' naming a "
            "geometry property. Set it on the type "
            "(update_entity_type over MCP); the app never "
            "passes coordinates to the pane. A wkt/geojson "
            "binding may add height_property + height_unit "
            "('m' | 'ft') and optional base_height_property "
            "to raise polygons as 3D massing on the terrain, "
            "and color_property + color_scale ('categorical' "
            "| 'numeric') to colour them; clicking a raised "
            "shape selects its entity like clicking its mark.",
            "on_state_change": "onStateChange(state) fires when what the "
            "pane shows changes: { selectedEntityId, "
            "nodeCount, edgeCount, totalEntities, "
            "hiddenNodeCount, loading, temporal, "
            "entityTypes, centerEntityIds, mapMode, "
            "regionLevel }. Read selectedEntityId to open "
            "the app's own detail for the record a viewer "
            "clicked on the map. For an app-owned modal, set card={false} from mount; "
            "resolve IDs outside the loaded list with getEntities([id], "
            "{ includeAll: true }), route by the returned type, and ignore stale "
            "responses. Show an unavailable state for missing or inaccessible records.",
            "controls": "boolean or { all?, viewSwitcher?, "
            "filters?, styling?, nodeSize?, "
            "regions?, canvasTools?, status?, "
            "timeline?, search?, inspector?, "
            "contextActions? }. nodeSize is the "
            "viewer's 'Size by connections' "
            "toggle and follows styling unless "
            "named.",
            "node_size": "nodeSize prop: how nodes and map "
            "points are sized (node size, size "
            "by connections, size by degree). "
            "'uniform' (default) draws every "
            "node the same size; 'connections' "
            "sizes by how many relationships "
            "each node has; 'pagerank' | "
            "'betweenness' | 'mention_count' "
            "size by that graph metric. Works "
            "with every control hidden, e.g. "
            "<EmbeddedNetworkPane "
            "nodeSize='connections' "
            "controls={false} />. A mapping "
            "source draws 'uniform' or "
            "'connections', and one whose "
            "mapping sets a numeric size column "
            "keeps that column. After mount, "
            "ref.command({ node_size: "
            "'connections' }) takes the same "
            "values.",
            "card": "Customizes the summary card a node click "
            "opens: one config or { default, by_type: "
            "{ <entity_type>: config } }. A config "
            "accepts title_property (an existing "
            "property key whose value replaces the "
            "entity name; omit it to title the card "
            "with the entity name), fields (ordered "
            "property keys to show; omit it for "
            "Lodge's curated facts, and never pass [] "
            "unless the card should show no "
            "properties at all), image (true for the "
            "entity's picture/avatar, or { property } "
            "holding an image URL), stats (false "
            "hides the counts row), and links ([{ "
            "label, href?, action? }]). href "
            "templates substitute {id} and "
            "{property_key}; links with action fire "
            "onCardLink(action, entityId) so the app "
            "can route to one of its own pages. "
            "card={false} opens no card: the click "
            "still selects the record, so read "
            "selectedEntityId from onStateChange and "
            "open the app's own detail modal.",
            "theme": "'light' or 'dark' pins the embedded "
            "pane's own chrome and canvas to that "
            "mode. Default follows the OPERATOR's "
            "Lodge theme, so a light-styled app "
            "viewed in dark Lodge shows a dark pane "
            "(a dark frame around the map). An app "
            "styled for one mode should always pass "
            "it.",
            "ref": "{ id, command(command) }",
            "note": "Renders one Lodge-native relational "
            "graph or map over the app placeholder. "
            "Use this component whenever the operator "
            "asks to embed or show Lodge's existing "
            "ontology graph, network, relationship "
            "view, or map; do not replace it with "
            "entity/relationship lists drawn through "
            "a charting library unless the operator "
            "explicitly requests a bespoke "
            "visualization. Any request to put "
            "ontology entities on a map (geocoded "
            "objects, latitude/longitude properties, "
            "sites, tracks) is the geographic view of "
            "this component; external mapping "
            "libraries (Leaflet, Mapbox, MapLibre, "
            "Google Maps) do not build inside apps — "
            "their remote stylesheets and image "
            "assets are unsupported by the app "
            "compiler. The app owns surrounding "
            "chrome and can show or hide each native "
            "control; controls=false is canvas-only "
            "and lockView fixes the configured mode. "
            "For a locked map, set graphs[0] to { "
            "kind: 'ontology', view: 'geographic' } "
            "with its geo_map_mode, label, imagery, "
            "map style, camera, and other initial "
            "pane settings; do not send a duplicate "
            "mount-time command. ref.command accepts "
            "single-pane network command fields after "
            "mount. The surface stays in the trusted "
            "Lodge document; the app receives no DOM, "
            "cookie, or API access from the host. "
            "EmbeddedNetworkWorkspace is a "
            "compatibility alias.",
        },
    },
    "layout_module": {
        "module": "@lodge/layout",
        "exports": ["AppShell"],
        "app_shell": {
            "signature": "<AppShell title icon? sections value onChange heading? toolbar? "
            "banner? padded? railBelow?>{content}</AppShell>",
            "sections": "[{ id, label, icon, count?, group?, alert? }]. icon is a "
            "lucide-react component (Building2) or an element; count is a real count of "
            "what the section holds, shown right-aligned and omitted when undefined; "
            "alert: true renders that count in the destructive color (and the rail icon), "
            "for counts that need attention; consecutive sections with the same group "
            "render under that group label.",
            "props": "value is the open section id and onChange(id) switches it; the app "
            "keeps that state. heading defaults to the open section's label; pass "
            "heading={false} when every section already draws its own title. toolbar holds "
            "the open section's filters and actions beside the heading. banner holds "
            "full-width status such as load progress or a load error with retry. "
            "padded=false gives full-bleed content such as a map. railBelow (default 900) "
            "is the width below which the sidebar starts as an icon rail.",
            "note": "Use AppShell as the root of every app with more than three top-level "
            "sections, in place of a row of top tabs. It fills the frame, draws the "
            "sidebar from the host's --sidebar tokens, collapses to an icon rail with "
            "tooltips and an expand control, supports arrow-key movement between "
            "sections, and makes the content beside it the page's only scroll area. The "
            "document never scrolls, so scroll the element matching "
            "'.lodge-shell__content' (for example to the top after a section change) "
            "instead of window. Do not restyle or rebuild it. Render dialogs as children "
            "inside it.",
        },
    },
    "video_module": {
        "module": "@lodge/video",
        "exports": ["VideoPane", "formatVideoClock", "frameAt", "timeOfFrame"],
        "video_pane": {
            "signature": "<VideoPane fileId? videoId? seekTo? events? "
            "selectedEventId? overlays? fps? autoPlay? "
            "muted? controls? keyboard? playbackRates? "
            "onFrame? onEventSelect? onReady? onError? "
            "className? style? ref? />",
            "events": "[{ id, time, end?, label?, color? }] in seconds "
            "on the video's own clock. They render as markers "
            "on the scrubber; clicking one or pressing [ / ] "
            "seeks to it and calls onEventSelect(event). "
            "selectedEventId highlights one.",
            "overlays": "[{ time, end?, shapes }] drawn over the "
            "picture on the frame containing time (or every "
            "frame through end). Shapes use 0..1 "
            "coordinates of the video frame: { kind: 'box', "
            "x, y, width, height }, { kind: 'line', x1, y1, "
            "x2, y2 }, { kind: 'point', x, y }, { kind: "
            "'polygon', points: [[x, y], ...] }, each with "
            "optional label and color.",
            "callbacks": "onFrame({ time, frame, fps, fpsSource, "
            "duration, paused, playbackRate, width, height "
            "}) for every frame shown, playing or after a "
            "seek: read time when the reviewer marks a "
            "moment. onReady fires once metadata loads; "
            "onError when the file cannot be played. Pass "
            "fps when the frame rate is known (a model run "
            "records it); otherwise the pane measures it "
            "during playback.",
            "ref": "{ seek(time), seekFrame(frame), stepFrames(n), play(), pause(), getState() }",
            "keyboard": "Space/K play-pause, Left/Right or , . one "
            "frame, Shift+Left/Right one second, J/L five "
            "seconds, [ ] previous/next event, Home/End.",
            "note": "Use VideoPane for any video or audio the operator "
            "wants to watch, review, or annotate inside an app; "
            "never fetch media bytes with getFileUrl. It "
            "streams by byte range from a playback URL it mints "
            "and refreshes itself, so full-length recordings "
            "play and seek without loading into memory. Typical "
            "review layout: a list of events beside the pane, "
            "selectedEventId and seekTo driven by the list, and "
            "onFrame(state).time written back through a "
            "governed operation when the reviewer confirms or "
            "corrects a moment. In published apps, authenticated "
            "organization members get full video and storyboard access "
            "under their live project permissions.",
        },
    },
    "in_app_approval": [
        "For per-case decisions in the app's own UI, create with "
        "applyOperation(name, { targetEntityId, parameters, approval: 'app' }) "
        "so Lodge does not open its dialog; load open cases with "
        "listOperationRuns({ status: 'pending_approval' }).",
        "One compact card per run: target_entity_name, operation_display_name, "
        "the proposed parameters as labelled values (parameter_schema titles), "
        "why (the app's own evidence, or payload.rationale on the 'created' "
        "event from getOperationRunEvents when an agent proposed it), "
        "source_refs, then Approve and Reject; Request revision only if "
        "review_decisions has it.",
        "approveOperationRun(run.id) / rejectOperationRun(run.id): disable the "
        "buttons while pending, show a 403 as 'You cannot approve this action', "
        "then reload the list. Hide both buttons when run.can_approve is false "
        "(the operation limits approvers or bars self-approval).",
        "A run in pending_output_review holds values an agent reported and is "
        "decided by a person in Lodge's approvals, never by app code: approve, "
        "reject, revision and parameter edits on it return 403 from an app. "
        "Show it as waiting for review. In history, show who decided with "
        "approved_by_display_name and output_reviewed_by_display_name.",
    ],
}
