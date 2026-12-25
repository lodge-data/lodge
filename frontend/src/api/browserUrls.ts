import { BASE_URL } from "./client";
import { getApiEnvironmentContext } from "./environmentContext";
import { viewedReadUrl } from "./viewAs";

/** Build a browser-native file URL with the same branch context as API fetches.
 * Media elements cannot attach the branch header used by ``apiFetch``. The
 * file-content route therefore accepts this branch query on safe reads only. */
export function fileContentUrl(projectId: string, fileId: string): string {
  const path = `/projects/${projectId}/files/${fileId}/content`;
  const environment = getApiEnvironmentContext();
  const branched =
    !environment?.environmentId || environment.projectId !== projectId
      ? `${BASE_URL}${path}`
      : `${BASE_URL}${path}?branch_id=${encodeURIComponent(environment.environmentId)}`;
  return viewedReadUrl(branched, path);
}

/** A browser-native read URL (an image, link or embed) for an API ``path``.
 * Such a request cannot carry the view-as header, so a view-as session names
 * itself in the query instead. ``query`` is appended as given. */
export function browserReadUrl(path: string, query = ""): string {
  return viewedReadUrl(`${BASE_URL}${path}${query}`, path);
}

/** Browser-native URL that downloads a project file. Viewing needs read
 * access; a download needs export access, so it is requested explicitly. */
export function fileDownloadUrl(projectId: string, fileId: string): string {
  const view = fileContentUrl(projectId, fileId);
  return `${view}${view.includes("?") ? "&" : "?"}download=1`;
}
