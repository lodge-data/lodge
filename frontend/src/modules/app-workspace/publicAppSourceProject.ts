import { UUID_PATTERN } from "./appRuntimeContext";
import type { PublicRouteTable } from "./publicAppRoutes";

/** The project id the page tells embedded panes the project is; no project has it. */
export const PUBLIC_EMBED_PROJECT = "00000000-0000-0000-0000-000000000000";

const PROJECT_ID = new RegExp(UUID_PATTERN.source, "i");

/**
 * The source project a request names: in the signed-in path
 * (`/projects/{source}/ontology/effective`, `/network/basemap/{source}/...`) or
 * in `query.project_id`. The app's own project is never named (`current`, the
 * placeholder id, anything that is not a project id), because the server's
 * default is the publication's project. Any project id is forwarded as
 * `project_id` and the server answers 404 for one the app does not read.
 */
export function namedSourceProject(
  table: PublicRouteTable,
  method: string,
  path: string,
  query: unknown,
): string | null {
  const fromQuery = (query as { project_id?: unknown } | null | undefined)?.project_id;
  for (const named of [table.projectOf(method, path), fromQuery]) {
    if (typeof named === "string" && PROJECT_ID.test(named) && named !== PUBLIC_EMBED_PROJECT) {
      return named.toLowerCase();
    }
  }
  return null;
}

/**
 * A body that names the project keeps a source project's id and says "the
 * app's own" otherwise: `current` becomes the placeholder id, which the server
 * reads as the publication's project.
 */
export function bodyWithProject(body: unknown): unknown {
  if (!body || typeof body !== "object" || Array.isArray(body) || !("project_id" in body)) {
    return body;
  }
  const named = (body as { project_id: unknown }).project_id;
  return typeof named === "string" && PROJECT_ID.test(named)
    ? body
    : { ...body, project_id: PUBLIC_EMBED_PROJECT };
}
