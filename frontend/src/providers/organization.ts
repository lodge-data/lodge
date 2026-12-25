import type { User } from "@/api/types";
import { clearOfflineCache } from "@/lib/offline/clearOfflineCache";

const key = "lodge:organization";

export function selectOrganization(user: User, id: string) {
  if (!Object.hasOwn(user.organizations ?? {}, id)) return;
  const destination = new URL("/research", user.organization_origin || location.origin);
  if (destination.origin !== location.origin) {
    destination.hash = "organization=" + id;
  } else {
    document.cookie = `lodge_org_${user.user_id}=${id}; Path=/; SameSite=Lax${location.protocol === "https:" ? "; Secure" : ""}`;
    localStorage.setItem(key, user.user_id + ":" + id);
  }
  clearOfflineCache();
  location.replace(destination.href);
}

export function watchOrganization(user: User) {
  const requested = new URLSearchParams(location.hash.slice(1)).get("organization");
  if (requested && requested !== user.tenant_id && !user.organization_origin)
    selectOrganization(user, requested);
  function changed(event: StorageEvent) {
    if (event.key === key && event.newValue?.startsWith(user.user_id + ":"))
      location.replace("/research");
  }
  window.addEventListener("storage", changed);
  return () => window.removeEventListener("storage", changed);
}
