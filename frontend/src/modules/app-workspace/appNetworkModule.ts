import networkBinarySource from "../network-analysis/network-binary-format.ts?raw";
import { NODE_SIZE_VALUES } from "../network-analysis/nodeSize";

// The packed parser is shared verbatim with Lodge's host UI. Its host build
// resolves defineSourceText through the active i18n provider; App Workspace
// runs in an isolated package graph, so the compiler maps that same import to
// this dependency-free source-text formatter. Parser failures are technical
// diagnostics and retain their English source text inside generated apps.
export const APP_NETWORK_I18N_MODULE_SOURCE = String.raw`
export function defineSourceText(defaultMessage, values = {}) {
  return defaultMessage.replace(/\{([^{}]+)\}/g, (placeholder, key) =>
    Object.hasOwn(values, key) ? String(values[key] ?? "") : placeholder,
  );
}
`;

// The app compiler receives the exact parser used by Lodge's own binary/GPU
// network surfaces plus a host bridge for Lodge's native graph pane.
// The visual component runs in a nested Lodge-controlled frame so it shares
// the app's scroll tree without exposing credentials or parent DOM access.
export const APP_NETWORK_MODULE_SOURCE = `${networkBinarySource}\n${String.raw`
import React, {
  forwardRef,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
} from "react";

const networkRpc = (method, args) => globalThis.__lodgeRpc(method, args);

/**
 * Mount one Lodge-native network pane over this placeholder. The app owns the
 * surrounding chrome and chooses exactly which native controls remain visible.
 *
 * initialView selects one native source and its starting state. Geography is
 * the ontology source's "view", not another source kind and not "view_mode":
 *   { graphs: [{ kind: "ontology", view: "geographic",
 *       geo_map_mode: "clusters", geo_show_labels: false,
 *       geo_show_imagery: true, geo_camera: { longitude, latitude, zoom,
 *       pitch, bearing } }], pane_states? }
 * Pane settings may be colocated on graphs[0] or supplied in pane_states[0];
 * pane_states[0] wins when both provide the same setting.
 * Do not wrap a graph in { source: ... }. "view_mode" is accepted only by
 * ref.command when changing an unlocked pane after mount.
 *
 * theme pins the embed to "light" or "dark". By default it follows the
 * OPERATOR's Lodge theme, so a light-styled app viewed in dark Lodge gets a
 * dark pane (visible as a dark frame around the map). An app that commits
 * to one look should pass its mode here.
 *
 * controls is true by default, false for canvas-only, or an object with an
 * optional all default and per-control booleans for
 * viewSwitcher, filters, styling, nodeSize, regions, canvasTools, status,
 * timeline, search, inspector, and contextActions. nodeSize is the viewer's
 * "Size by connections" toggle; it follows styling unless named. lockView
 * prevents commands from changing the relational/geographic mode.
 * On a map, status stays out of the way unless a read failed or the data is
 * behind, and timeline appears only when the records have a position history
 * to replay. Name either one (true or false) to decide it yourself.
 *
 * nodeSize sets how nodes and map points are sized (node size / size by
 * connections / size by degree):
 *   "uniform" (default) -- every node the same size
 *   "connections"       -- by how many relationships each node has
 *   "pagerank" | "betweenness" | "mention_count" -- by that graph metric
 * It applies with every control hidden (controls={false} or
 * { all: false }). A mapping source draws "uniform" or "connections" (its
 * rows carry no graph metrics), and one whose mapping sets a numeric size
 * column keeps sizing by that column. After mount, ref.command({ node_size }) takes
 * the same values.
 *
 * card customizes the summary card a node click opens: one config or
 * { default, by_type } with per-entity-type overrides. A config accepts
 * title_property (an existing property key; omit it to keep the entity name),
 * fields (ordered property keys; omit it for Lodge's curated facts, and pass
 * [] only when the card should show no properties at all), image (true for the
 * entity's picture/avatar, or { property } holding an image URL), stats (false hides
 * the counts row), and links ([{ label, href?, action? }] -- href templates
 * substitute {id} and {property_key}; action links invoke onCardLink).
 * onCardLink receives (action, entityId) when a viewer clicks an action
 * link, so the app can route to one of its own pages. card={false} opens no
 * card: the click still selects the record, so read selectedEntityId from
 * onStateChange and open the app's own detail.
 *
 * onStateChange receives what the map is SHOWING whenever that changes:
 * { selectedEntityId, nodeCount, edgeCount, totalEntities, hiddenNodeCount,
 * loading, temporal: { startEpochSeconds, endEpochSeconds,
 * playheadEpochSeconds, rate } | null, entityTypes, centerEntityIds,
 * mapMode, regionLevel }. This is how a panel beside the map charts what the
 * operator is looking at: read selectedEntityId to chart one entity, and
 * temporal.playheadEpochSeconds to follow the replay clock. It fires only on
 * change, so an idle map is silent, and temporal is null while the pane is in
 * "All time" -- no instant, rather than an instant of zero.
 *
 * The forwarded ref exposes { id, command(command) }. Commands accept the
 * single-pane fields from the agent's network control capability, including
 * filters (entity_types, relationship_types, min_mention_count, max_nodes,
 * center_entity_id (string or string[] — arrays union neighbourhoods), hops, property_filters -- typed filters keyed by
 * property name, {"kind":"multi","values":[...]} or
 * {"kind":"range"|"daterange","min":...,"max":...}), styling (node_size,
 * color_mode, color_property -- colour by any offered ontology property,
 * time-series latest values included; null returns to entity-type colours),
 * selection/search, and the geo_* state fields.
 */
export const EmbeddedNetworkPane = forwardRef(function EmbeddedNetworkPane(
  {
    embedId: requestedId,
    initialView = {},
    controls = true,
    lockView = false,
    card = null,
    theme = null,
    nodeSize,
    onCardLink,
    onStateChange,
    className,
    style,
    ...props
  },
  forwardedRef,
) {
  const frameRef = useRef(null);
  const idRef = useRef(
    requestedId || "network-" + globalThis.crypto.randomUUID(),
  );
  const mountedRef = useRef(false);
  const firstConfigurationRef = useRef(true);
  // JSON drops an undefined nodeSize, so an unset prop sends nothing.
  const configuration = JSON.stringify({
    ...initialView,
    embed_options: {
      controls,
      lockView,
      card,
      theme,
      nodeSize: resolveNodeSize(nodeSize),
    },
  });
  const configuredView = useMemo(
    () => JSON.parse(configuration),
    [configuration],
  );
  const initialConfiguredViewRef = useRef(configuredView);
  const configurationRef = useRef(configuration);
  const id = idRef.current;
  const onCardLinkRef = useRef(onCardLink);
  onCardLinkRef.current = onCardLink;
  const onStateChangeRef = useRef(onStateChange);
  onStateChangeRef.current = onStateChange;

  useEffect(() => {
    const registry = globalThis.__lodgeEmbedEvents;
    if (!registry) return undefined;
    return registry.on(id, (name, payload) => {
      if (name === "pane-state") {
        if (onStateChangeRef.current && payload) onStateChangeRef.current(payload);
        return;
      }
      if (name !== "card-link" || !onCardLinkRef.current) return;
      const action = payload && typeof payload.action === "string" ? payload.action : "";
      const entityId =
        payload && typeof payload.entityId === "string" ? payload.entityId : "";
      if (action && entityId) onCardLinkRef.current(action, entityId);
    });
  }, [id]);

  // "Where this came from" on a node or map mark. The pane's frame names the
  // point in its own coordinates; only this frame knows where the pane sits
  // right now, so it adds that offset and asks the host for the menu over
  // the same bridge the SDK's value tags use. The host validates the
  // references and reads provenance as the viewer.
  useEffect(() => {
    const onMessage = (event) => {
      const frame = frameRef.current;
      if (!frame || event.source !== frame.contentWindow) return;
      const data = event.data;
      if (!data || data.type !== "lodge-network-value-menu") return;
      const box = frame.getBoundingClientRect();
      void networkRpc("valueMenu", {
        x: box.left + Number(data.x),
        y: box.top + Number(data.y),
        refs: data.refs,
        derived: data.derived === true,
        how: data.how,
        label: data.label,
      }).catch((error) => console.error(error));
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  useImperativeHandle(
    forwardedRef,
    () => ({
      id,
      command: (command) => networkRpc("networkEmbedCommand", { id, command }),
    }),
    [id],
  );

  useEffect(() => {
    const frame = frameRef.current;
    if (!frame) return;
    let disposed = false;
    const syncLayout = () => {
      if (disposed) return;
      const rect = frame.getBoundingClientRect();
      // React can commit the iframe while an ancestor is still being sized.
      // A zero-area frame is a transient layout state, not an invalid embed.
      // Wait for ResizeObserver instead of poisoning the app session with a
      // rejected mount request that can never reconnect.
      if (rect.width <= 0 || rect.height <= 0) return;
      const nextRect = {
        x: rect.x,
        y: rect.y,
        width: rect.width,
        height: rect.height,
      };
      if (!mountedRef.current) {
        mountedRef.current = true;
        void networkRpc("networkEmbedMount", {
          id,
          rect: nextRect,
          initialView: initialConfiguredViewRef.current,
        });
        return;
      }
      void networkRpc("networkEmbedLayout", { id, rect: nextRect });
    };
    const observer = new ResizeObserver(syncLayout);
    observer.observe(frame);
    syncLayout();
    return () => {
      disposed = true;
      observer.disconnect();
      if (mountedRef.current) {
        mountedRef.current = false;
        void networkRpc("networkEmbedUnmount", { id });
      }
    };
  }, [id]);

  useEffect(() => {
    if (firstConfigurationRef.current) {
      firstConfigurationRef.current = false;
      return;
    }
    if (configuration === configurationRef.current) return;
    configurationRef.current = configuration;
    if (mountedRef.current) {
      void networkRpc("networkEmbedConfigure", {
        id,
        initialView: configuredView,
      });
    }
  }, [configuration, configuredView, id]);

  return (
    <iframe
      ref={frameRef}
      src={"/app-network-embed-host.html#" + encodeURIComponent(id)}
      title="Lodge network"
      sandbox="allow-scripts"
      className={className}
      style={{ minHeight: 320, width: "100%", border: 0, display: "block", ...style }}
      data-lodge-network-embed={id}
      {...props}
    />
  );
});

const NODE_SIZE_VALUES = ${JSON.stringify(NODE_SIZE_VALUES)};
const warnedNodeSizes = new Set();

// An unknown nodeSize is reported once in the console and rendered at the
// uniform default, so a typo is visible to the author without taking the
// app down.
function resolveNodeSize(value) {
  if (value === undefined || value === null) return undefined;
  if (NODE_SIZE_VALUES.includes(value)) return value;
  const key = String(value);
  if (!warnedNodeSizes.has(key)) {
    warnedNodeSizes.add(key);
    console.error(
      "EmbeddedNetworkPane: nodeSize must be one of " +
        NODE_SIZE_VALUES.join(", ") +
        '; got "' + key + '". Rendering uniform.',
    );
  }
  return undefined;
}

// Compatibility alias for apps created before the embed became a single,
// app-configurable pane instead of a nested workspace shell.
export const EmbeddedNetworkWorkspace = EmbeddedNetworkPane;
`}`;
