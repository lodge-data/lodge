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
  status: boolean;
  timeline: boolean;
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
