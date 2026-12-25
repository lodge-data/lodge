import { IconCheck } from "@tabler/icons-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import { ApiRequestError } from "@/api/client";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/providers/AuthProvider";
import { actorLabel, formatVerb, relativeTime } from "@/modules/activity/verbs";
import {
  listNotifications,
  markAllRead,
  markRead,
  type NotificationItem,
} from "@/modules/notifications/api";
import { NOTIFICATIONS_REFRESH_EVENT } from "@/modules/notifications/events";
import { clickthroughFor } from "@/modules/notifications/routing";
import { defineSourceText, useI18n } from "@/lib/i18n";

/** Adapt a NotificationItem to ``ActivityEntry``-shape so it can flow
 * through ``formatVerb``. ``actor_id`` is now populated from the
 * server-side JOIN (PR inbox-actor-name) — passing the real value
 * forward-proofs any future verb case that wants to phrase
 * attribution into the label itself ("Mark added a member"). The
 * inbox uses the visible "By {actor}" subtitle today, but if the
 * formatter shifts a verb's phrasing to inline the actor, the
 * inbox automatically gets the right rendering instead of a
 * silently null-filled string.
 */
function notificationLabel(n: NotificationItem): string {
  return formatVerb({
    id: n.id,
    verb: n.verb,
    actor_id: n.actor_id,
    actor_display_name: null,
    project_id: n.project_id,
    asset_kind: n.asset_kind,
    asset_id: n.asset_id,
    payload: n.payload,
    emitted_at: n.delivered_at,
  });
}

function errMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiRequestError) return e.message || fallback;
  return fallback;
}

export function NotificationCenterPanel({
  initialUnreadCount,
  active = true,
  onClose,
  onUnreadCountChange,
  onSavingChange,
}: {
  initialUnreadCount: number;
  active?: boolean;
  onClose: () => void;
  onUnreadCountChange: (count: number) => void;
  onSavingChange?: (saving: boolean) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [unreadCount, setUnreadCountState] = useState(initialUnreadCount);
  const [err, setErr] = useState<string | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(true);
  const activeRef = useRef(active);
  const savingRef = useRef(false);
  const mountedRef = useRef(true);
  const navigate = useNavigate();
  // Suppress the "By {actor}" prefix when the actor IS the
  // recipient (saved-search alerts emit a self-event). Reading
  // ``user`` once at the top is fine — the inbox is gated by
  // RequireAuth so user is non-null by the time the dropdown
  // renders.
  const { user } = useAuth();
  const currentUserId = user?.user_id ?? null;
  // Tracks the in-flight refresh so a fast toggle (open → close)
  // can abort the leftover fetch instead of letting its response
  // land after the user has moved on, silently overwriting state +
  // racing optimistic mark-read updates. Also aborted on unmount.
  const refreshAbortRef = useRef<AbortController | null>(null);

  const commitUnreadCount = useCallback(
    (count: number) => {
      setUnreadCountState(count);
      onUnreadCountChange(count);
    },
    [onUnreadCountChange],
  );

  const refresh = useCallback(async () => {
    if (savingRef.current) return;
    refreshAbortRef.current?.abort();
    const controller = new AbortController();
    refreshAbortRef.current = controller;
    try {
      const res = await listNotifications({
        limit: 20,
        signal: controller.signal,
      });
      // Only commit results from the LATEST refresh — a stale
      // response from a previously-aborted fetch could still
      // resolve here if the abort raced the network round-trip.
      if (controller.signal.aborted || refreshAbortRef.current !== controller)
        return;
      setItems(res.notifications);
      commitUnreadCount(res.unread_count);
      setLoadErr(null);
      setLoading(false);
    } catch (e) {
      if (controller.signal.aborted || refreshAbortRef.current !== controller)
        return;
      // Don't blow away existing items on transient failure — just
      // surface the error in the dropdown when it's open.
      setLoadErr(errMessage(e, "Unable to load notifications"));
      setLoading(false);
    }
  }, [commitUnreadCount]);

  // Abort any pending refresh on unmount so its result doesn't try
  // to setState on an unmounted component.
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      refreshAbortRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    activeRef.current = active;
  }, [active]);

  // Refresh on open; retain the last page while it loads.
  useEffect(() => {
    let active = true;
    queueMicrotask(() => {
      if (active && activeRef.current) void refresh();
    });
    return () => {
      active = false;
    };
  }, [active, refresh]);

  useEffect(() => {
    const onDocumentCommentRefresh = () => {
      if (activeRef.current) void refresh();
    };
    window.addEventListener(
      NOTIFICATIONS_REFRESH_EVENT,
      onDocumentCommentRefresh,
    );
    return () =>
      window.removeEventListener(
        NOTIFICATIONS_REFRESH_EVENT,
        onDocumentCommentRefresh,
      );
  }, [refresh]);

  const markNotificationsRead = useCallback(
    async (id?: string): Promise<boolean> => {
      if (savingRef.current) return false;
      savingRef.current = true;
      setSaving(true);
      onSavingChange?.(true);
      setErr(null);
      // A list request started before the write must never restore stale unread state.
      refreshAbortRef.current?.abort();
      const previousItems = items;
      const previousCount = unreadCount;
      const stamp = new Date().toISOString();
      setItems(
        items.map((n) =>
          !n.read_at && (!id || n.id === id) ? { ...n, read_at: stamp } : n,
        ),
      );
      commitUnreadCount(id ? Math.max(0, unreadCount - 1) : 0);
      try {
        if (id) await markRead([id]);
        else await markAllRead(items[0]?.delivered_at);
        return mountedRef.current;
      } catch (e) {
        if (mountedRef.current) {
          setItems(previousItems);
          commitUnreadCount(previousCount);
          setErr(
            errMessage(
              e,
              id ? "Failed to mark read" : "Failed to mark all read",
            ),
          );
        }
        return false;
      } finally {
        savingRef.current = false;
        onSavingChange?.(false);
        if (mountedRef.current) setSaving(false);
        if (mountedRef.current && activeRef.current) {
          void refresh();
        } else if (!activeRef.current) {
          window.dispatchEvent(new Event(NOTIFICATIONS_REFRESH_EVENT));
        }
      }
    },
    [commitUnreadCount, items, onSavingChange, refresh, unreadCount],
  );

  return (
    <div className="absolute right-0 top-full z-50 mt-2">
      <div
        role="menu"
        className="w-96 max-h-[70vh] overflow-hidden rounded-md border border-border bg-popover shadow-lg"
      >
        <div className="flex items-center justify-between border-b border-border px-3 py-2">
          <div className="text-sm font-semibold">{i18nT("Notifications")}</div>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void markNotificationsRead()}
            disabled={saving || unreadCount === 0 || items.length === 0}
            aria-label={i18nT("Mark all as read")}
          >
            <IconCheck size={14} className="mr-1" />
            {i18nT("Mark all read")}
          </Button>
        </div>
        {(err || loadErr) && (
          <div
            role="alert"
            className="border-b border-border px-3 py-2 text-xs text-destructive"
          >
            {err || loadErr}
          </div>
        )}
        <div className="max-h-[60vh] overflow-y-auto">
          {items.length === 0 && !err && !loadErr && (
            <div className="px-3 py-6 text-center text-sm text-muted-foreground">
              {loading
                ? i18nT("Loading notifications…")
                : i18nT("You're all caught up.")}
            </div>
          )}
          {items.map((n) => {
            const label = notificationLabel(n);
            // Compose a complete sentence for screen readers:
            // "Unread: 3 new matches for stale-tagged" — without
            // this, the assembled accessible name from the visible
            // body is dominated by the read/unread dot's
            // aria-label and the button label is unhelpfully
            // ambiguous between rows.
            const ariaLabel = n.read_at
              ? label
              : defineSourceText("Unread: {value0}", { value0: label });
            return (
              <button
                key={n.id}
                type="button"
                aria-label={ariaLabel}
                disabled={saving}
                onClick={async () => {
                  // Keep failures visible instead of closing on an unsaved read.
                  if (!n.read_at && !(await markNotificationsRead(n.id)))
                    return;
                  if (!activeRef.current) return;
                  const target = n.target_available ? clickthroughFor(n) : null;
                  if (target) {
                    onClose();
                    navigate(target);
                  }
                }}
                className={`flex w-full items-start gap-3 border-b border-border px-3 py-2 text-left text-sm last:border-b-0 hover:bg-surface-hover ${
                  n.read_at ? "opacity-60" : ""
                }`}
              >
                <div className="mt-1 flex-shrink-0">
                  <span
                    className={`inline-block h-2 w-2 rounded-full ${
                      n.read_at ? "bg-transparent" : "bg-primary"
                    }`}
                    aria-label={n.read_at ? i18nT("read") : i18nT("unread")}
                  />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="truncate font-medium">{label}</div>
                  <div className="text-xs text-muted-foreground">
                    {/* Show actor only when it's a real user AND
                      not the recipient. saved_search.alert sets
                      actor_id to the saved-search owner (also the
                      recipient) so showing "By {self}" on a
                      personal alert reads as a bug. System events
                      (actor_id NULL) have no useful "By system"
                      prefix either. Mirrors the activity feed's
                      actor-label convention with the additional
                      self-suppression that only the inbox needs. */}
                    {n.actor_id &&
                      n.actor_display_name &&
                      n.actor_id !== currentUserId && (
                        <>
                          <span>
                            {i18nRich("By {value0}", { value0: actorLabel(n) })}
                          </span>
                          {" · "}
                        </>
                      )}
                    {n.asset_kind ? (
                      <>
                        <span>{n.asset_kind}</span>
                        {" · "}
                      </>
                    ) : null}
                    {n.target_available ? null : (
                      <>
                        <span>{i18nT("No longer available")}</span>
                        {" · "}
                      </>
                    )}
                    {relativeTime(n.delivered_at)}
                  </div>
                </div>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
