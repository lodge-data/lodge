import {
  IconCloud,
  IconFlame,
  IconLoader2,
  IconRefresh,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import {
  getFirecrawlIntegrationStatus,
  type FirecrawlIntegrationStatus,
} from "@/modules/admin/integrations/api";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function FirecrawlSection() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [status, setStatus] = useState<FirecrawlIntegrationStatus | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setLoadError(null);
    try {
      const next = await getFirecrawlIntegrationStatus(signal);
      if (signal?.aborted) return;
      setStatus(next);
    } catch (err: unknown) {
      if (signal?.aborted) return;
      setLoadError(
        err instanceof Error ? err.message : defineSourceText("Failed to load Firecrawl status"),
      );
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    const ac = new AbortController();
    void load(ac.signal);
    return () => ac.abort();
  }, [load]);

  const refresh = async () => {
    try {
      await load();
    } catch {
      // load owns error state.
    }
    toast.success(i18nT("Firecrawl status refreshed"));
  };

  return (
    <div className="mx-auto max-w-2xl space-y-5 p-6">
      <div>
        <div className="flex items-center gap-2">
          <IconFlame size={20} />
          <h2 className="text-base font-semibold">{i18nT("Firecrawl")}</h2>
        </div>
        <p className="mt-2 text-sm text-muted-foreground">
          {i18nT(
            "Firecrawl powers web search, scrape, map, and crawl connector nodes. Lodge uses a self-hosted Firecrawl service by default; Firecrawl Cloud can be used by setting the Cloud base URL and API key on a Firecrawl node.",
          )}
        </p>
      </div>

      <Separator />

      {loadError ? (
        <p
          className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive"
          data-testid="admin-firecrawl-error"
        >
          {loadError}
        </p>
      ) : loading && status === null ? (
        <p className="text-sm text-muted-foreground">
          <IconLoader2 className="mr-1 inline animate-spin" size={14} />
          {i18nRich("Checking local Firecrawl…")}
        </p>
      ) : status ? (
        <div className="space-y-4">
          <section className="rounded-md border p-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold">
                  {i18nT("Self-hosted Firecrawl")}
                </h3>
                <p className="mt-1 text-xs text-muted-foreground">
                  {i18nT(
                    "Lodge connector nodes can use this without an API key.",
                  )}
                </p>
              </div>
              <StatusPill running={status.local_status === "running"} />
            </div>
            <dl className="mt-4 grid gap-3 text-sm">
              <div>
                <dt className="text-xs text-muted-foreground">
                  {i18nT("Default URL")}
                </dt>
                <dd className="mt-1 font-mono text-xs">
                  {status.local_base_url}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">
                  {i18nT("What happens")}
                </dt>
                <dd className="mt-1 text-muted-foreground">
                  {status.local_status === "running"
                    ? i18nT(
                        "Firecrawl connector nodes can run now using the local service.",
                      )
                    : i18nT(
                        "Firecrawl connector nodes will fail unless you start the local service or configure Firecrawl Cloud on the node.",
                      )}
                </dd>
              </div>
              {status.local_message ? (
                <div>
                  <dt className="text-xs text-muted-foreground">
                    {i18nT("Last check")}
                  </dt>
                  <dd className="mt-1 font-mono text-xs text-destructive">
                    {status.local_message}
                  </dd>
                </div>
              ) : null}
            </dl>
          </section>

          <section className="rounded-md border p-4">
            <div className="flex items-start gap-2">
              <IconCloud size={18} className="mt-0.5 text-muted-foreground" />
              <div>
                <h3 className="text-sm font-semibold">
                  {i18nT("Firecrawl Cloud")}
                </h3>
                <p className="mt-1 text-sm text-muted-foreground">
                  {status.cloud_message}
                </p>
                <p className="mt-3 text-xs text-muted-foreground">
                  {i18nRich("Cloud base URL: <tag0>{value0}</tag0>", {
                    value0: status.cloud_base_url,
                    tag0: (chunks) => (
                      <span className="font-mono">{chunks}</span>
                    ),
                  })}
                </p>
              </div>
            </div>
          </section>
        </div>
      ) : null}

      <Button
        type="button"
        variant="outline"
        onClick={() => void refresh()}
        disabled={loading}
        data-testid="admin-firecrawl-refresh"
      >
        {loading ? (
          <IconLoader2 size={14} className="mr-1.5 animate-spin" />
        ) : (
          <IconRefresh size={14} className="mr-1.5" />
        )}{" "}
        {i18nT("{value0} Refresh status", { value0: " " })}
      </Button>
    </div>
  );
}

function StatusPill({ running }: { running: boolean }) {
  const { t: i18nT } = useI18n();
  return (
    <span
      className={
        running
          ? "rounded-full border border-emerald-500/40 bg-emerald-500/10 px-2.5 py-1 text-xs font-medium text-emerald-600"
          : "rounded-full border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-xs font-medium text-amber-600"
      }
      data-testid="admin-firecrawl-status"
    >
      {running
        ? i18nT("Local Firecrawl running")
        : i18nT("Local Firecrawl not running")}
    </span>
  );
}
