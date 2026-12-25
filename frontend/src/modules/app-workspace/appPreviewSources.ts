import { apiFetch } from "@/api/client";
import {
  READ_REQUEST_HEADER,
  projectPathSegment,
} from "@/api/environmentContext";
import { CURRENT_PROJECT } from "../../../../sdks/typescript/src/ontology";
import { AppApiRequestError } from "./appApiErrors";
// Type only: the publication module also pulls in the app compiler.
import type { PublicAppPublicationState } from "./appPublication";
import { UUID_PATTERN } from "./appRuntimeContext";

/**
 * The other projects an app reads in the App Workspace preview.
 *
 * The preview reads as the signed-in person. It may name another project only
 * when the app's live publication reads that project (a source its own managers
 * approved) and the person reads it too; the server answers that list as the
 * publication's `viewer_source_project_ids`. Every read still goes to the
 * ordinary signed-in routes, which check the person's access to the project
 * again. A source is read only: an app writes to its own project alone.
 */

/** How long one answer serves the preview before it is asked again, so an
 *  approval or revocation reaches an open preview within this window. */
const SOURCES_TTL_MS = 15_000;

const cached = new Map<
  string,
  { fetchedAt: number; ids: Promise<readonly string[]> }
>();

/** The source projects the app reads in this preview, lowercased. */
export function previewSourceProjects(
  workspaceId: string | undefined,
): Promise<readonly string[]> {
  if (!workspaceId || !UUID_PATTERN.test(workspaceId)) {
    return Promise.resolve([]);
  }
  const now = Date.now();
  const hit = cached.get(workspaceId);
  if (hit && now - hit.fetchedAt < SOURCES_TTL_MS) return hit.ids;
  // Not bound to one request's signal: the answer is shared by every request
  // of the preview, and one cancelled read must not fail the others.
  const ids = apiFetch<PublicAppPublicationState>(
    `/app-workspaces/${encodeURIComponent(workspaceId)}/publication`,
  ).then((state) =>
    (state.publication?.viewer_source_project_ids ?? []).map((id) =>
      id.toLowerCase(),
    ),
  );
  const entry = { fetchedAt: now, ids };
  cached.set(workspaceId, entry);
  ids.catch(() => {
    if (cached.get(workspaceId) === entry) cached.delete(workspaceId);
  });
  return ids;
}

/** Forget every cached answer (tests, and a preview that must re-ask now). */
export function clearPreviewSourceProjects(): void {
  cached.clear();
}

/**
 * The project ids a request names: its path's project segment
 * (`projectPathSegment`, the one the branch decision reads), each `project_id` of its query, and a body's top-level `project_id`.
 * `current` and anything that is not a project id are not names: the host
 * pins them to the app's own project.
 */
export function namedProjects(
  path: string,
  query: unknown,
  body?: unknown,
): string[] {
  const field = (value: unknown) =>
    value && typeof value === "object" && !Array.isArray(value)
      ? (value as { project_id?: unknown }).project_id
      : undefined;
  const named = [projectPathSegment(path), field(body)].concat(field(query) as unknown[]);
  return [
    ...new Set(
      named
        .filter(
          (value): value is string =>
            typeof value === "string" && UUID_PATTERN.test(value),
        )
        .map((value) => value.toLowerCase()),
    ),
  ];
}

export const SOURCE_NOT_READ =
  "The app named a project it does not read. Declare it as a source project of the published app; the preview reads it once that project's managers approve it and you can read it.";
export const SOURCE_READ_ONLY =
  "A source project is read only; an app writes only to its own project.";

/**
 * Where an SDK request runs: the app's own project or one source project it
 * reads, its path with that project written as the `current` sentinel (so one
 * allowlist and one write classification serve both), and, for a source, the
 * header that declares the request a read. The URL then addresses the source,
 * so `apiEnvironmentHeaders` reads its Main rather than the preview's branch of
 * the app's own project, for a GET or a POST that only reads alike.
 * Throws the request error the app sees for any other project, or a write.
 */
export async function requestProject(
  projectId: string,
  workspaceId: string | undefined,
  request: { path?: unknown; query?: unknown; body?: unknown },
  isWrite: (path: string) => boolean,
): Promise<{
  project: string;
  path: unknown;
  read: { headers?: Record<string, string> };
}> {
  const rawPath = request.path;
  if (typeof rawPath !== "string") {
    return { project: projectId, path: rawPath, read: {} };
  }
  const own = projectId.toLowerCase();
  const sentinel = (id: string) =>
    rawPath.replace(
      new RegExp(`/projects/${id.replace(/[^0-9a-z-]/gi, "")}/`, "i"),
      `/projects/${CURRENT_PROJECT}/`,
    );
  const query = request.query as Record<string, unknown> | undefined;
  const peer = query?.resolved_project_id;
  if (peer != null && (typeof peer !== "string" || !UUID_PATTERN.test(peer) ||
      (peer.toLowerCase() !== own && !(await previewSourceProjects(workspaceId)).includes(peer.toLowerCase())))) {
    throw new AppApiRequestError(SOURCE_NOT_READ);
  }
  const foreign = namedProjects(rawPath, request.query, request.body).filter(
    (id) => id !== own,
  );
  if (foreign.length === 0) {
    return { project: projectId, path: sentinel(projectId), read: {} };
  }
  if (foreign.length > 1) throw new AppApiRequestError(SOURCE_NOT_READ);
  const source = foreign[0];
  if (isWrite(sentinel(source))) throw new AppApiRequestError(SOURCE_READ_ONLY);
  if (!(await previewSourceProjects(workspaceId)).includes(source)) {
    throw new AppApiRequestError(SOURCE_NOT_READ);
  }
  return {
    project: source,
    path: sentinel(source),
    read: { headers: { [READ_REQUEST_HEADER]: "1" } },
  };
}
