import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/utils";
import {
  defineSourceText,
  defineText,
  useI18n,
  type LocalizedText,
  getActiveLocale,
} from "@/lib/i18n";

/**
 * Public system status page.
 *
 * Unauthenticated — the whole point is users can self-serve
 * "is the system up?" without logging in. Reads
 * `/api/status` which is cached server-side at 10s so the
 * page is safe to poll. Renders a compact card per component
 * with a coloured dot for operational/degraded/down and an
 * optional user-facing message.
 */

type ComponentStatusValue = "operational" | "degraded" | "down";

interface ComponentStatus {
  name: string;
  status: ComponentStatusValue;
  message?: string | null;
}

interface SystemStatus {
  overall: ComponentStatusValue;
  components: ComponentStatus[];
  checked_at: string;
}

const DISPLAY_NAMES: Record<string, string> = {
  database: "Database",
  cache: "Cache",
  search: "Search",
  object_storage: "Object storage",
};

const DOT_CLASS: Record<ComponentStatusValue, string> = {
  operational: "bg-emerald-500",
  degraded: "bg-amber-500",
  down: "bg-red-500",
};

const OVERALL_COPY: Record<
  ComponentStatusValue,
  { headline: LocalizedText; tone: string }
> = {
  operational: {
    headline: defineText("All systems operational"),
    tone: "text-emerald-700 dark:text-emerald-300",
  },
  degraded: {
    headline: defineText("Some systems degraded"),
    tone: "text-amber-700 dark:text-amber-300",
  },
  down: {
    headline: defineText("Service disruption"),
    tone: "text-red-700 dark:text-red-300",
  },
};

function displayName(raw: string): string {
  return DISPLAY_NAMES[raw] ?? raw.replace(/_/g, " ");
}

function formatChecked(iso: string): string {
  try {
    return new Date(iso).toLocaleString(getActiveLocale());
  } catch {
    return iso;
  }
}

export function StatusPage() {
  const { t: i18nT } = useI18n();
  const [data, setData] = useState<SystemStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const res = await fetch("/api/status");
        if (!res.ok) {
          throw new Error(defineSourceText("status endpoint returned {value0}", { value0: res.status }));
        }
        const body = (await res.json()) as SystemStatus;
        if (!cancelled) {
          setData(body);
          setError(null);
        }
      } catch {
        // The endpoint being unreachable IS a status signal —
        // render an explicit "cannot reach the server" state
        // rather than a generic spinner.
        if (!cancelled) {
          setError(defineSourceText("Unable to reach the status service. The API may be down."));
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    load();
    // Auto-refresh every 30s so a user with the page open gets
    // updates. Server-side cache at 10s means each refresh
    // doesn't re-probe.
    const id = window.setInterval(load, 30_000);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, []);

  return (
    <div className="min-h-screen bg-background px-4 py-12">
      <div className="mx-auto w-full max-w-2xl">
        <div className="mb-6 flex items-center justify-between">
          <h1 className="text-2xl font-semibold tracking-tight">
            {i18nT("System status")}
          </h1>
          <Link
            to="/login"
            className="text-sm text-muted-foreground hover:text-foreground"
          >
            {i18nT("Back to login")}
          </Link>
        </div>

        {loading && !data && (
          <p className="text-sm text-muted-foreground">
            {i18nT("Checking current status…")}
          </p>
        )}

        {error && (
          <Card>
            <CardContent className="py-6">
              <div className="flex items-center gap-3">
                <span
                  className={cn("h-2.5 w-2.5 rounded-full", DOT_CLASS.down)}
                />
                <p className="text-sm text-red-700 dark:text-red-300">
                  {error}
                </p>
              </div>
            </CardContent>
          </Card>
        )}

        {data && (
          <>
            <Card className="mb-4">
              <CardHeader className="pb-2">
                <CardTitle
                  className={cn("text-lg", OVERALL_COPY[data.overall].tone)}
                >
                  {i18nT(OVERALL_COPY[data.overall].headline)}
                </CardTitle>
              </CardHeader>
              <CardContent className="pt-0 text-xs text-muted-foreground">
                {i18nT("Checked {value0}", {
                  value0: formatChecked(data.checked_at),
                })}
              </CardContent>
            </Card>

            <Card>
              <CardContent className="p-0">
                <ul className="divide-y divide-border">
                  {data.components.map((c) => (
                    <li
                      key={c.name}
                      className="flex items-start gap-3 px-4 py-3"
                    >
                      <span
                        className={cn(
                          "mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full",
                          DOT_CLASS[c.status],
                        )}
                        aria-label={c.status}
                      />
                      <div className="flex-1">
                        <div className="flex items-center justify-between">
                          <span className="text-sm font-medium">
                            {displayName(c.name)}
                          </span>
                          <span className="text-xs uppercase tracking-wide text-muted-foreground">
                            {c.status}
                          </span>
                        </div>
                        {c.message && (
                          <p className="mt-0.5 text-xs text-muted-foreground">
                            {c.message}
                          </p>
                        )}
                      </div>
                    </li>
                  ))}
                </ul>
              </CardContent>
            </Card>
          </>
        )}
      </div>
    </div>
  );
}
