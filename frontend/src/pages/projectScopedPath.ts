export const DEFAULT_AUTHENTICATED_PROJECT_SUFFIX = "/home";

export function projectScopedPath(
  projectId: string,
  suffix: string,
  search: string,
): string {
  return `/projects/${projectId}${suffix}${search}`;
}
