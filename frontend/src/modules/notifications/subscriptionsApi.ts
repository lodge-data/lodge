import { apiFetch } from "@/api/client";

export type DeliveryChannel = "in_app" | "email" | "slack";

export interface NotificationSubscription {
  id: string;
  user_id: string;
  project_id: string;
  asset_kind: string | null;
  asset_id: string | null;
  delivery: DeliveryChannel;
  verb_patterns: Record<string, unknown>;
  paused_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface SubscriptionCreateBody {
  project_id: string;
  delivery: DeliveryChannel;
  asset_kind?: string | null;
  asset_id?: string | null;
  verb_patterns?: Record<string, unknown>;
}

export interface SubscriptionUpdateBody {
  delivery?: DeliveryChannel;
  verb_patterns?: Record<string, unknown>;
}

/** Base path for the logged-in user's own subscriptions; when
 * `targetUserId` is provided (admin mode) we use the on-behalf-of
 * surface instead. Keeps the component code path-agnostic. */
function basePath(targetUserId?: string | null): string {
  return targetUserId
    ? `/admin/users/${targetUserId}/subscriptions`
    : "/notifications/subscriptions";
}

export function listSubscriptions(
  targetUserId?: string | null,
): Promise<NotificationSubscription[]> {
  return apiFetch<NotificationSubscription[]>(basePath(targetUserId));
}

export function createSubscription(
  body: SubscriptionCreateBody,
  targetUserId?: string | null,
): Promise<NotificationSubscription> {
  return apiFetch<NotificationSubscription>(basePath(targetUserId), {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function pauseSubscription(
  id: string,
  targetUserId?: string | null,
): Promise<NotificationSubscription> {
  return apiFetch<NotificationSubscription>(
    `${basePath(targetUserId)}/${id}/pause`,
    { method: "POST" },
  );
}

export function resumeSubscription(
  id: string,
  targetUserId?: string | null,
): Promise<NotificationSubscription> {
  return apiFetch<NotificationSubscription>(
    `${basePath(targetUserId)}/${id}/resume`,
    { method: "POST" },
  );
}

export function deleteSubscription(
  id: string,
  targetUserId?: string | null,
): Promise<void> {
  return apiFetch<void>(`${basePath(targetUserId)}/${id}`, {
    method: "DELETE",
  });
}

export interface NotificationEventType {
  value: string;
  label: string;
  description: string;
  category: string;
}

export function listNotificationEventTypes(): Promise<NotificationEventType[]> {
  return apiFetch<NotificationEventType[]>(
    "/notifications/subscriptions/event-types",
  );
}

export function updateSubscription(
  id: string,
  body: SubscriptionUpdateBody,
  targetUserId?: string | null,
): Promise<NotificationSubscription> {
  return apiFetch<NotificationSubscription>(`${basePath(targetUserId)}/${id}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}
