export interface NetworkPaneVisibility {
  viewSwitcher: boolean;
  filters: boolean;
  styling: boolean;
  /** The "Size by connections" toggle. App embeds default it to whatever
   *  ``styling`` resolves to, so hiding styling hides it unless the app
   *  turns it back on by name. */
  nodeSize: boolean;
  regions: boolean;
  canvasTools: boolean;
  /** The footer: counts and projection state. ``"problems"`` (an app
   *  map's default) shows a read that failed or data that is behind, and nothing
   *  while all is well. */
  status: boolean | "problems";
  /** Replay controls. ``"recorded"`` (the app default) shows them on a map
   *  only when its records have a recorded position history to replay. */
  timeline: boolean | "recorded";
  search: boolean;
  inspector: boolean;
  contextActions: boolean;
}

export const DEFAULT_NETWORK_PANE_VISIBILITY: NetworkPaneVisibility = {
  viewSwitcher: true,
  filters: true,
  styling: true,
  nodeSize: true,
  regions: true,
  canvasTools: true,
  status: true,
  timeline: true,
  search: true,
  inspector: true,
  contextActions: true,
};
