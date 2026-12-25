import type { NetworkSourceSelection } from "./DatasetSwitcher";

/**
 * Build the URL-backed workspace payload.
 *
 * The URL is the source of truth for pane identity and view mode even after a
 * backing workspace has been auto-created. Keeping ``graphs`` beside the
 * workspace id prevents a freshly changed URL (for example, switching to the
 * geographic view) from being replaced by an older asynchronous settings
 * read while that write is still in flight.
 */
export function networkViewInitialData(
  graphs: NetworkSourceSelection[],
  workspaceId: string | null,
): Record<string, unknown> {
  return workspaceId ? { workspace_id: workspaceId, graphs } : { graphs };
}
