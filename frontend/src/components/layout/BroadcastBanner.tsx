import { IconAlertTriangle, IconInfoCircle, IconX } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { useAuth } from "@/providers/AuthProvider";
import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";

interface ActiveBroadcast {
  id: string;
  message: string;
  severity: "info" | "warning" | "critical";
  dismissible: boolean;
}

const POLL_INTERVAL_MS = 60_000;
const DISMISSED_STORAGE_KEY = "lodge.dismissedBroadcasts";

function loadDismissed(): Set<string> {
  try {
    const raw = sessionStorage.getItem(DISMISSED_STORAGE_KEY);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed)) return new Set(parsed);
  } catch {
    // ignore
  }
  return new Set();
}

function saveDismissed(dismissed: Set<string>): void {
  try {
    sessionStorage.setItem(
      DISMISSED_STORAGE_KEY,
      JSON.stringify(Array.from(dismissed)),
    );
  } catch {
    // ignore
  }
}

function severityStyles(severity: string): {
  bg: string;
  icon: React.ReactNode;
} {
  if (severity === "critical") {
    return {
      bg: "border-destructive/40 bg-destructive/10 text-destructive",
      icon: <IconAlertTriangle className="h-4 w-4" />,
    };
  }
  if (severity === "warning") {
    return {
      bg: "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
      icon: <IconAlertTriangle className="h-4 w-4" />,
    };
  }
  return {
    bg: "border-blue-500/40 bg-blue-500/10 text-blue-700 dark:text-blue-300",
    icon: <IconInfoCircle className="h-4 w-4" />,
  };
}

export function BroadcastBanner({
  projectId = null,
  initialDelayMs = 0,
}: {
  projectId?: string | null;
  initialDelayMs?: number;
}) {
  const { t: i18nT } = useI18n();
  const { user } = useAuth();
  const [messages, setMessages] = useState<ActiveBroadcast[]>([]);
  const [dismissed, setDismissed] = useState<Set<string>>(() =>
    loadDismissed(),
  );

  useEffect(() => {
    let cancelled = false;
    let interval: number | null = null;
    const endpoint = user
      ? `/broadcast/active/authenticated${
          projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""
        }`
      : "/broadcast/active";

    const fetchMessages = async () => {
      try {
        const data = await apiFetch<ActiveBroadcast[]>(endpoint);
        if (!cancelled) setMessages(data);
      } catch {
        // Broadcast fetch failures are non-fatal; silently drop.
      }
    };

    const initialFetch = window.setTimeout(() => {
      void fetchMessages();
      interval = window.setInterval(() => {
        void fetchMessages();
      }, POLL_INTERVAL_MS);
    }, initialDelayMs);

    return () => {
      cancelled = true;
      window.clearTimeout(initialFetch);
      if (interval !== null) window.clearInterval(interval);
    };
  }, [initialDelayMs, projectId, user]);

  const dismiss = (id: string) => {
    const next = new Set(dismissed);
    next.add(id);
    setDismissed(next);
    saveDismissed(next);
  };

  const visible = messages.filter((m) => !dismissed.has(m.id));
  if (visible.length === 0) return null;

  return (
    <div className="flex flex-col">
      {visible.map((msg) => {
        const { bg, icon } = severityStyles(msg.severity);
        return (
          <div
            key={msg.id}
            className={cn(
              "flex items-center gap-2 border-b px-4 py-2 text-xs",
              bg,
            )}
          >
            {icon}
            <span className="flex-1">{msg.message}</span>
            {msg.dismissible && (
              <button
                onClick={() => dismiss(msg.id)}
                className="rounded p-0.5 hover:bg-black/10 dark:hover:bg-white/10"
                aria-label={i18nT("Dismiss")}
              >
                <IconX className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
}
