export const SUBDOMAIN_PATTERN = /^[a-z0-9][a-z0-9-]{0,61}[a-z0-9]$/;

const COMMON_RESERVED_SLUGS = new Set([
  "admin",
  "api",
  "app",
  "apps",
  "auth",
  "docs",
  "ide",
  "lodge",
  "login",
  "mail",
  "www",
]);

/** Derive a clean RFC-1123 subdomain suggestion from an app's display name. */
export function slugifySubdomain(name: string): string {
  const slug = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 63)
    .replace(/-+$/g, "");
  if (!SUBDOMAIN_PATTERN.test(slug) || COMMON_RESERVED_SLUGS.has(slug)) {
    return "";
  }
  return slug;
}
