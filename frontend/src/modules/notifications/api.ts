import { apiFetch } from "@/api/client";

export interface NotificationItem {
  id: string;
  event_id: string;
  delivery: string;
  project_id: string | null;
  asset_kind: string | null;
  asset_id: string | null;
  read_at: string | null;
  delivered_at: string;
  /** Verb of the source DomainEvent — used by the inbox UI for
   * verb-aware label rendering. Always present (server-joined). */
  verb: string;
  /** Opaque per-verb payload (string-keyed; values vary). The inbox
   * formatter reads specific keys per known verb. */
  payload: Record<string, unknown>;
  /** Actor who triggered the source event. ``null`` for system
   * events. */
  actor_id: string | null;
  /** Server-hydrated display name of the actor (LEFT OUTER JOIN
   * on users). ``null`` when actor is system. Email intentionally
   * NOT exposed — same convention as activity-feed entries. */
  actor_display_name: string | null;
  /** ``false`` when the asset this notification points at no longer
   * exists (deleted, or created on a branch that was purged). The row
   * stays readable; it just has nowhere to navigate. */
  target_available: boolean;
}

export interface NotificationList {
  notifications: NotificationItem[];
  unread_count: number;
}

export interface NotificationUnreadCount {
  unread_count: number;
}

export async function getUnreadCount(
  opts: { signal?: AbortSignal } = {},
): Promise<NotificationUnreadCount> {
  return apiFetch<NotificationUnreadCount>("/notifications/unread-count", {
    signal: opts.signal,
  });
}

export async function listNotifications(
  opts: { unreadOnly?: boolean; limit?: number; signal?: AbortSignal } = {},
): Promise<NotificationList> {
  const params = new URLSearchParams();
  if (opts.unreadOnly) params.set("unread_only", "true");
  if (opts.limit) params.set("limit", String(opts.limit));
  const qs = params.toString();
  return apiFetch<NotificationList>(`/notifications${qs ? `?${qs}` : ""}`, {
    signal: opts.signal,
  });
}

export async function markRead(ids: string[]): Promise<number> {
  const res = await apiFetch<{ updated: number }>("/notifications/read", {
    method: "POST",
    body: JSON.stringify({ ids }),
  });
  return res.updated;
}

export async function markAllRead(before?: string): Promise<number> {
  const res = await apiFetch<{ updated: number }>("/notifications/read-all", {
    method: "POST",
    body: JSON.stringify(before ? { before } : {}),
  });
  return res.updated;
}
