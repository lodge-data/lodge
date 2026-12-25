import { UUID } from "./appApiProxyBridge";

/**
 * Map an SDK API path onto a published app's serving route.
 *
 * The manifest describes transport routes, not per-app permissions. Read and
 * authenticated-operation tables both use the public path
 * (under `/api/public-apps/{token}`) and the signed-in path the SDK and the
 * embedded network pane request (`source_path`). The public path is the
 * signed-in path without its project: `/projects/{project_id}/ontology/x`
 * becomes `/ontology/x`, `/network/basemap/{project_id}/{style}/config`
 * becomes `/network/basemap/{style}/config`. Parameters keep their order, so
 * one renamed to avoid the link's own `{token}` still lines up.
 */

export interface PublicAppRoute {
  method: string;
  path: string;
  /** The signed-in path this route serves; absent, the same as `path`. */
  source_path?: string;
}

interface CompiledRoute {
  method: string;
  pattern: RegExp;
  /** For each capture group: whether it is the project (dropped). */
  projectGroups: boolean[];
  publicPath: string;
}

const PARAMETER = /(\{[a-z_]+(?::path)?\})/;

function compile(route: PublicAppRoute): CompiledRoute {
  const projectGroups: boolean[] = [];
  const pattern = (route.source_path ?? route.path)
    .split(PARAMETER)
    .map((part) => {
      if (!PARAMETER.test(part) || !part.startsWith("{")) {
        return part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      }
      const name = part.slice(1, -1);
      projectGroups.push(name === "project_id");
      if (name.endsWith(":path")) return "(.+)";
      if (name === "entity_id") return `(${UUID})`;
      return "([^/]{1,200})";
    })
    .join("");
  return {
    method: route.method.toUpperCase(),
    pattern: new RegExp(`^${pattern}$`, "i"),
    projectGroups,
    publicPath: route.path,
  };
}

function fill(template: string, values: string[]): string {
  let index = 0;
  return template.replace(/\{[a-z_]+(?::path)?\}/g, () => values[index++] ?? "");
}

export interface PublicRouteTable {
  /** The public path of `method path` (no query), or null when none serves it. */
  resolve: (method: string, path: string) => string | null;
  /**
   * The project the signed-in path names (`/projects/{project}/...`,
   * `/network/basemap/{project}/...`), or null when the route names none. The
   * public path drops it; the caller forwards it as `project_id` when it is a
   * source project, and the server decides whether the app reads it.
   */
  projectOf: (method: string, path: string) => string | null;
  /** Whether some route serves `path` as a GET (the cacheable form of a read). */
  servesGet: (path: string) => boolean;
}

export function publicRouteTable(
  routes: readonly PublicAppRoute[],
): PublicRouteTable {
  const compiled = routes.map(compile);
  const find = (method: string, path: string) => {
    // Captured parameters become URL path segments. Refuse traversal before
    // interpolating them beneath the publication token (including URL escapes).
    try {
      if (path.split("/").some((part) => {
        const decoded = decodeURIComponent(part);
        return decoded === "." || decoded === ".." || /[/\\]/.test(decoded);
      })) return null;
    } catch {
      return null;
    }
    const wanted = method.toUpperCase();
    for (const route of compiled) {
      if (route.method !== wanted) continue;
      const found = route.pattern.exec(path);
      if (found) return { route, captured: found.slice(1) };
    }
    return null;
  };
  const resolve = (method: string, path: string): string | null => {
    const found = find(method, path);
    if (!found) return null;
    const values = found.captured.filter((_, index) => !found.route.projectGroups[index]);
    return fill(found.route.publicPath, values);
  };
  const projectOf = (method: string, path: string): string | null => {
    const found = find(method, path);
    const index = found ? found.route.projectGroups.indexOf(true) : -1;
    return found && index >= 0 ? (found.captured[index] ?? null) : null;
  };
  return {
    resolve,
    projectOf,
    servesGet: (path) => resolve("GET", path) !== null,
  };
}
