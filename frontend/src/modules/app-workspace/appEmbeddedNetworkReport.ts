import type { AppEmbeddedNetworkView } from "./appEmbeddedNetwork";
import type { EmbeddedNetworkPaneState } from "./appEmbeddedNetworkState";
import type { AppNetworkPanePicture } from "./appNetworkPanePicture";

const PANE_LOAD_MAX_MS = 10_000;
/** A pane says "not loading" before its first request too, so an empty one is
 *  believed only after this long. */
const PANE_EMPTY_MS = 5_000;
const PANE_LOAD_POLL_MS = 250;
/** From the records arriving to the marks and map tiles being drawn. */
const PANE_DRAW_MS = 1_200;
/** Pictures are large; more panes than this on one screen report no picture. */
const MAX_PANE_PICTURES = 2;

export interface EmbeddedNetworkReport {
  id: string;
  rect: AppEmbeddedNetworkView["rect"];
  workspaceId: string | null;
  graphCount: number;
  views: string[];
  /** What the pane says it shows; null when it never loaded. */
  showing: EmbeddedNetworkPaneState | null;
  text: string;
  picture: string | null;
}

/** What each embedded map or network shows, once it has loaded its records. */
export async function reportEmbeddedNetworks(
  views: AppEmbeddedNetworkView[],
  stateOf: (id: string) => EmbeddedNetworkPaneState | undefined,
  pictureOf: (id: string) => Promise<AppNetworkPanePicture | null>,
): Promise<EmbeddedNetworkReport[]> {
  if (views.length === 0) return [];
  const pause = (ms: number) =>
    new Promise((resolve) => globalThis.setTimeout(resolve, ms));
  const loaded = (waited: number) =>
    views.every(({ id }) => {
      const state = stateOf(id);
      return (
        state?.loading === false &&
        (state.nodeCount > 0 || waited >= PANE_EMPTY_MS)
      );
    });
  for (
    let waited = 0;
    !loaded(waited) && waited < PANE_LOAD_MAX_MS;
    waited += PANE_LOAD_POLL_MS
  ) {
    await pause(PANE_LOAD_POLL_MS);
  }
  await pause(PANE_DRAW_MS);
  return Promise.all(
    views.map(async (view, index) => {
      const seen =
        index < MAX_PANE_PICTURES
          ? await pictureOf(view.id).catch(() => null)
          : null;
      const graphs = Array.isArray(view.initialData.graphs)
        ? view.initialData.graphs
        : [];
      return {
        id: view.id,
        rect: view.rect,
        workspaceId:
          typeof view.initialData.workspace_id === "string"
            ? view.initialData.workspace_id
            : null,
        graphCount: graphs.length,
        views: graphs
          .map((graph: unknown) =>
            graph && typeof graph === "object"
              ? (graph as Record<string, unknown>).view
              : null,
          )
          .filter((name): name is string => typeof name === "string"),
        showing: stateOf(view.id) ?? null,
        text: seen?.text ?? "",
        picture: seen?.picture ?? null,
      };
    }),
  );
}
