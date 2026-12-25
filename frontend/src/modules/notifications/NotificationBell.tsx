import { useCallback, useEffect, useRef, useState } from "react";

import { ShellBellIcon } from "@/components/layout/ShellIcons";

import { getUnreadCount } from "@/modules/notifications/api";
import { NOTIFICATIONS_REFRESH_EVENT } from "@/modules/notifications/events";
import { useI18n } from "@/lib/i18n";

import { NotificationCenterPanel } from "@/modules/notifications/NotificationCenter";

const POLL_MS = 30_000;
const INITIAL_COUNT_DELAY_MS = 1_200;

export function NotificationBell({
  initialOpen = false,
}: {
  initialOpen?: boolean;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(initialOpen);
  const [hasOpened, setHasOpened] = useState(initialOpen);
  const [unreadCount, setUnreadCount] = useState(0);
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const wrapperRef = useRef<HTMLDivElement | null>(null);
  const countAbortRef = useRef<AbortController | null>(null);

  const onSavingChange = useCallback((pending: boolean) => {
    savingRef.current = pending;
    setSaving(pending);
    if (pending) countAbortRef.current?.abort();
  }, []);

  const refreshCount = useCallback(async () => {
    if (savingRef.current) return;
    countAbortRef.current?.abort();
    const controller = new AbortController();
    countAbortRef.current = controller;
    try {
      const res = await getUnreadCount({ signal: controller.signal });
      if (controller.signal.aborted || countAbortRef.current !== controller)
        return;
      setUnreadCount(res.unread_count);
    } catch (e) {
      if ((e as Error)?.name === "AbortError") return;
    }
  }, []);

  useEffect(() => {
    if (open || saving) return;
    const id = window.setTimeout(() => {
      void refreshCount();
    }, INITIAL_COUNT_DELAY_MS);
    return () => {
      window.clearTimeout(id);
      countAbortRef.current?.abort();
    };
  }, [open, saving, refreshCount]);

  useEffect(() => {
    // The open panel owns the count through its list response. Two concurrent
    // readers can otherwise race a confirmed mark-read back to an old badge.
    if (open || saving) return;
    const onRefresh = () => {
      void refreshCount();
    };
    window.addEventListener(NOTIFICATIONS_REFRESH_EVENT, onRefresh);
    return () =>
      window.removeEventListener(NOTIFICATIONS_REFRESH_EVENT, onRefresh);
  }, [open, saving, refreshCount]);

  useEffect(() => {
    if (open || saving) return;
    const id = window.setInterval(() => {
      void refreshCount();
    }, POLL_MS);
    return () => window.clearInterval(id);
  }, [open, saving, refreshCount]);

  useEffect(() => {
    if (!open) return;
    function onClick(e: MouseEvent) {
      if (
        wrapperRef.current &&
        !wrapperRef.current.contains(e.target as Node)
      ) {
        setOpen(false);
      }
    }
    document.addEventListener("mousedown", onClick);
    return () => document.removeEventListener("mousedown", onClick);
  }, [open]);

  return (
    <div ref={wrapperRef} className="relative">
      <button
        type="button"
        onClick={() => {
          setHasOpened(true);
          setOpen((current) => !current);
        }}
        aria-label={i18nT("Notifications{value0}", {
          value0: unreadCount
            ? i18nT(" ({count, plural, one {# unread} other {# unread}})", {
                count: unreadCount,
              })
            : "",
        })}
        aria-haspopup="true"
        aria-expanded={open}
        className="relative inline-flex size-7 items-center justify-center rounded-sm text-muted-foreground hover:bg-surface-hover hover:text-foreground"
      >
        <ShellBellIcon size={18} />
        {unreadCount > 0 && (
          <span
            className="absolute -right-0.5 -top-0.5 inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-destructive px-1 text-caption font-semibold text-white"
            data-testid="notification-unread-badge"
          >
            {unreadCount > 99 ? "99+" : unreadCount}
          </span>
        )}
      </button>
      {hasOpened ? (
        <div hidden={!open}>
          <NotificationCenterPanel
            active={open}
            initialUnreadCount={unreadCount}
            onClose={() => setOpen(false)}
            onUnreadCountChange={setUnreadCount}
            onSavingChange={onSavingChange}
          />
        </div>
      ) : null}
    </div>
  );
}
