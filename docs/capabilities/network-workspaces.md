---
hide_table_of_contents: true
title: Network workspaces
description: Explore the ontology as a graph or on a map, inspect entities with summary cards, and publish the same views inside applications.
---

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';

# Network workspaces

A network workspace is a live view of the project's ontology: entities as
nodes, relationships as edges. It is a project asset like any other — create
one from **Library** with **New → Network workspace**. The same
canvas renders relational, geographic, and spatial views of the same data.
Applications can embed any view, and the interactions described here
work the same inside an embed.

Use the toolbar's graph view selector to choose **World**, **Operational**, or
**Both**. World shows physical assets and product structure;
Operational shows jobs, commitments, reservations, and decisions. The combined
view includes relationships between both groups. Each view has its own cached
projection and background refresh, and follows the same project and branch
access rules.

## The graph view

The graph view lays out entities and their typed relationships. The toolbar
switches between relational, geographic, and spatial views, and the footer reports how much
of the projection is currently on canvas. Small graphs draw every loaded
relationship; larger overviews sample connections while preserving those attached
to a selected node. The footer distinguishes loaded and drawn connections.

<AnnotatedScreenshot
  src="/img/investigate/network-graph-view.png?v=1659d3d2f9fd"
  width={948}
  alt="A network workspace showing a supply network of suppliers, shipments, and exceptions as a graph."
  caption="The graph view of a supply network. The footer counts nodes and edges; the search box finds a node by name."
  callouts={[
    {label: "View switcher", x: 25.105, y: 5.367, width: 9.705, height: 3.955},
    {label: "Search nodes", x: 0.633, y: 5.085, width: 24.051, height: 4.520},
    {label: "Projection status", x: 84.589, y: 97.034, width: 14.778, height: 2.684},
  ]}
/>

Relationships from table mappings appear alongside individually stored relationships.
Repeated source observations produce one graph connection per relationship, while
the source evidence remains available for inspection. Time bounds span those
observations; an unspecified bound stays open. Graphs and exports use the same
branch, review, access, and canonical entity rules. Updating or removing a source
observation refreshes the graph and its downloadable artifacts.

When a property-index repair finishes, graph refresh also renews property colors
and property-filtered map windows, even if the connections and layout stay the
same. Merging property spellings or binding a raw property schedules this refresh
automatically. A render that races a newer refresh is rejected and can be retried;
it cannot replace the newer result with old property values.

Search for a node by name and choose a result to focus it. The selected name
is highlighted in cyan while the other nodes, names, and ordinary connections
are dimmed. Clearing the selection restores their normal appearance.
Search remains available while a map is loading or its filtered view is empty.
Choosing a result outside the map's selected entity types opens its card while
preserving the current map and layer filters.

## Node summary cards

Clicking a node opens a summary card at the click point with the most valuable
information about that entity: its name and type, connection and mention
counts, and its key properties. The card is the fastest way to triage a node
without leaving the canvas. Connection counts include every link you may read,
including links beyond the visible preview. Resting the pointer over a node or search result
prepares its card before you open it. Configured briefs include the score,
recorded trend and grouped connections in that preparation. The fields and brief stay ready together even when one response takes longer. Moving to another
node cancels preparation that has not started; opening a card still reads any
missing content normally. Prepared answers are shared briefly within the current
branch and sign-in and cleared when those change or a write occurs.

<AnnotatedScreenshot
  src="/img/investigate/node-summary-card.png?v=2ca294211534"
  width={440}
  alt="A node summary card for a supplier entity, showing stats and key properties."
  caption="Click any node to get its summary card. Open details expands the full entity panel."
  callouts={[
    {label: "Name and type", x: 5.227, y: 7.297, width: 76.818, height: 9.459},
    {label: "Key properties", x: 5.227, y: 26.892, width: 89.545, height: 27.703},
    {label: "Open details", x: 2.500, y: 84.865, width: 95.000, height: 8.919},
    {label: "Customize the card", x: 82.955, y: 7.297, width: 6.364, height: 7.568},
  ]}
/>

What the card shows is configurable per entity type. Anyone with schema-write
permission can click the pencil on a card to edit it in place: choose which
properties appear, toggle the entity avatar, and add links. The layout is
saved for every card of that entity type in the project. In application
embeds, links on the card can point at pages inside the app, so a card can
jump straight from a node to the app's own detail view.

## The entity details panel

**Open details** expands the full side panel: the operational snapshot,
context (where the entity came from), attached evidence, and its
relationships with their sources.

<AnnotatedScreenshot
  src="/img/investigate/entity-details-panel.png?v=0334d4ca143b"
  width={447}
  alt="The entity details side panel showing operational snapshot, context, and relationships with evidence."
  caption="The details panel shows where the entity came from and every relationship with its evidence trail."
  callouts={[
    {label: "Operational snapshot", x: 2.237, y: 18.566, width: 95.526, height: 10.054},
    {label: "Source context", x: 2.237, y: 29.931, width: 95.526, height: 7.103},
    {label: "Relationships with evidence", x: 2.237, y: 64.793, width: 95.526, height: 27.318},
  ]}
/>

## The geographic view

Graph and geographic placement refreshes prepare the default world map and up to three recently requested
world views, including their type filters, property filters, labels and colors.
Demand stays within the same project, branch and graph view and expires after
seven days. Viewport and relationship-focused windows are built when requested.

Entity types with a geographic binding (latitude/longitude properties, sites,
tracks) render on a basemap in the geographic view. The map key lists the
types on the map with their colors and counts, and the timeline bar scrubs
temporal data through time. New maps open in **All time**, showing recorded
history without a playhead filter. The overview timeline spans the earliest
through the latest recorded relationship or location date; open-ended facts do
not extend its axis to today. Starting replay uses that full span. An explicitly
saved time selection is kept.
Use the timeline or **Live** to choose a time, and **All time** to return to
the complete history.

### Map overlays

A project can publish its own raster overlays on the geographic view, such as a
modelled noise contour, a DEM hillshade or a flood-depth grid. Each overlay is
a PNG or WebP image with WGS84 bounds (`[west, south, east, north]`), stored as
an ordinary project file and published under a key. It may be bound to one
entity, such as the site it describes. The map key lists every project overlay
with a switch, and shows an overlay's legend (a title and up to 24 colour
stops) while it is on, whatever the timeline's position. Published apps show the
same switches. Each overlay sets its own opacity and its `draw_order`: zones sit
at 0, so a negative order paints under the zones and zero or above paints over
them, and a higher order is nearer the viewer. Place labels and the map's marks
always stay on top.

Publish an overlay by uploading its image
(`POST /api/network/geo/overlays/{project_id}/{key}/upload`, multipart `image`
plus a JSON `settings` field) or by naming a file the project already holds
(`PUT /api/network/geo/overlays/{project_id}/{key}` with `file_id` and the
settings). Publishing an existing key replaces it in place, so panes and apps
that show it pick up the new image. `DELETE` on the same path stops publishing
it, and the image stays a project file. A function file output can publish
itself the same way with a `geo_overlay` declaration (see
[Coding agents](../api/coding-agents.md)).

Uploads follow the project file-upload limits. Only still PNG and WebP images
are accepted, up to 8192 pixels a side and 16.7 million pixels in all. Bounds
must lie within ±85.0511° latitude and must not cross the antimeridian.
Overlays belong to Main: publishing from a branch is refused, and branches show
Main's overlays. An overlay is shown only to people who can read its file and,
when it is bound to one, its entity.

The image is treated as a north-up WGS84 grid. Lodge serves a Web Mercator
rendition that keeps the image's exact colours, so legend colours match the
map, and each row lands on its own latitude.
Switch overlays on in a saved view or an app pane with `geo_overlays`, for
example `["noise_contours"]`.

An entity placed from its location history (a type whose latitude and
longitude are dated properties) is one dot in its type's color, at its place
for the chosen time. **All time** adds its earlier places as grey **Earlier
place** marks, drawn beneath the dots of whoever is there now. Amber **Latest
known place** marks are reserved for live position feeds, where the label says
how old the last report is. Entities created or linked by hand appear on the
map without a manual rebuild: the write queues the graph refresh itself.

<AnnotatedScreenshot
  src="/img/investigate/network-map-view.png?v=9e6dca0926c1"
  width={948}
  alt="The geographic view showing shipment entities plotted across the United States."
  caption="Geo-bound entities plot on the map. The key is scrollable when many types or values are on the canvas."
  callouts={[
    {label: "Map key", x: 76.582, y: 12.288, width: 22.363, height: 15.607},
    {label: "Timeline controls", x: 15.506, y: 92.797, width: 68.987, height: 4.520},
  ]}
/>

Clicking a marker opens the same summary card as the graph view, positioned at
the marker.

<AnnotatedScreenshot
  src="/img/investigate/map-node-summary-card.png?v=9685f50fd14e"
  width={948}
  alt="A node summary card opened from a shipment marker on the map."
  caption="Summary cards work identically on the map — click a marker to inspect the entity in place."
  callouts={[
    {label: "Summary card", x: 20.042, y: 12.218, width: 44.304, height: 42.867},
  ]}
/>

When several entities sit at the same coordinates, the map draws one hub;
clicking it fans the coincident markers out around the point so each one can
be selected individually. Zooming out clusters nearby markers; zooming in
separates them again.

## The spatial view

Governed GLB models and entity placements render the ontology in local metric
space. Select a placed part to emphasize its connected parts and draw the
governed relationships whose endpoints are both present in that model revision.
The summary card lists those connections and lets you move directly between
related parts; **Open details** keeps the complete evidence and relationship
record in the inspector. Relationship lines are an ontology overlay, not geometry
invented from an unplaced or unresolved entity.

The spatial canvas supports reconstructed, scan, overlay, and split views. Its
summary card stays within the 3D canvas at narrow pane widths so it does not hide
the adjacent inspector.

## Publishing and embedding

A network view can be embedded inside an application built in Lodge, with the
graph, map, or spatial view preselected, the camera positioned, and the chrome reduced to
exactly the controls the app needs. Embedded views stay live against the
project ontology and keep the summary-card interactions, so an app gets the
full investigation surface without rebuilding it. See
[Applications](./applications.md) for how apps declare an embedded network
pane.
