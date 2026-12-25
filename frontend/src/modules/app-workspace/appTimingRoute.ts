/**
 * A request path as the route it belongs to, safe to keep and report.
 *
 * Everything that varies per request is replaced: ids become `:id`, the asset
 * kind and time-series property become `:kind` and `:property`, the project
 * sentinel becomes `:project`, and anything after `?` or `#` is cut. What
 * remains is a word from the host's route allowlist, so the template names a
 * kind of request and can never identify an entity, a person, or a search.
 *
 * Callers pass only paths the host has already matched against its allowlist;
 * the segment check below is a second guard, not the authority.
 */
const STATIC_SEGMENT = /^[a-z][a-z0-9_-]{0,40}$/;
/** Any id-shaped segment, even one the bridges would reject. */
const ID_SEGMENT =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const NUMERIC_SEGMENT = /^[0-9]+$/;

export function appRouteTemplate(path: string): string {
  const clean = path.split(/[?#]/, 1)[0];
  const segments = clean.split("/").filter(Boolean);
  const template = segments.map((segment, index) => {
    if (ID_SEGMENT.test(segment) || NUMERIC_SEGMENT.test(segment)) {
      return ":id";
    }
    if (segments[0] === "assets" && index === 1) return ":kind";
    if (segments[0] === "projects" && index === 1) return ":project";
    if (
      segments[0] === "ontology" &&
      segments[1] === "entities" &&
      segments[3] === "timeseries" &&
      index === 4
    ) {
      return ":property";
    }
    return STATIC_SEGMENT.test(segment) ? segment : ":param";
  });
  return `/${template.join("/")}`;
}
