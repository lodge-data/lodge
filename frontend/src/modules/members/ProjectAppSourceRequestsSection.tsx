import { IconApps, IconCheck, IconX } from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { ApiRequestError } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import { Pill } from "@/components/ui/pill";
import type { PillTone } from "@/components/ui/pill-tones";
import { getActiveLocale, useI18n } from "@/lib/i18n";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  decideAppSourceRequest,
  listAppSourceRequests,
  type AppSourceRequest,
} from "./appSourceRequestsApi";

const TONE: Record<AppSourceRequest["status"], PillTone> = {
  pending: "warn",
  approved: "good",
  revoked: "danger",
};

/**
 * Published apps that ask to read this project. Approving lets the app's
 * viewers read the project's records for as long as the person who published
 * the app can read it too. Revoking ends that on the app's next request.
 * Listing needs the capability that reads project members and deciding the one
 * that manages them, so the section hides itself from anyone else.
 */
export function ProjectAppSourceRequestsSection({ projectId }: { projectId: string }) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [requests, setRequests] = useState<AppSourceRequest[]>([]);
  const [state, setState] = useState<"loading" | "ready" | "hidden" | "error">(
    "loading",
  );
  const [busy, setBusy] = useState<string | null>(null);

  const refresh = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const next = await listAppSourceRequests(projectId, signal);
        if (signal?.aborted) return;
        setRequests(next);
        setState("ready");
      } catch (failure) {
        if (signal?.aborted) return;
        setState(
          failure instanceof ApiRequestError && failure.status === 404
            ? "hidden"
            : "error",
        );
      }
    },
    [projectId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    return () => controller.abort();
  }, [refresh]);

  const statusLabel: Record<AppSourceRequest["status"], string> = {
    pending: i18nT("Waiting for approval"),
    approved: i18nT("Approved"),
    revoked: i18nT("Revoked"),
  };

  async function decide(request: AppSourceRequest, decision: "approve" | "revoke") {
    if (decision === "revoke") {
      const ok = await confirm({
        title: i18nT("Stop {value0} reading this project?", {
          value0: request.app_name,
        }),
        description:
          request.status === "pending"
            ? i18nT("The request is refused. Its publisher can ask again.")
            : i18nT(
                "The app stops reading this project on its next request. Its publisher can ask again, and you decide again.",
              ),
        confirmLabel: i18nT("Revoke"),
        variant: "destructive",
      });
      if (!ok) return;
    }
    setBusy(request.id);
    try {
      await decideAppSourceRequest(projectId, request.id, decision);
      toast.success(
        decision === "approve"
          ? i18nT("{value0} can read this project", { value0: request.app_name })
          : i18nT("{value0} no longer reads this project", {
              value0: request.app_name,
            }),
      );
      await refresh();
    } catch (failure) {
      toast.error(extractErrorMessage(failure, i18nT("The decision could not be saved.")));
    } finally {
      setBusy(null);
    }
  }

  if (state === "hidden") return null;

  return (
    <section className="mt-6" aria-label={i18nT("Published apps that read this project")}>
      <h2 className="mb-3 flex items-center gap-2 text-base font-semibold">
        <IconApps className="h-4 w-4 text-muted-foreground" />
        {i18nT("Published apps that read this project")}
      </h2>
      {state === "loading" ? (
        <div className="text-xs text-muted-foreground">{i18nT("Loading…")}</div>
      ) : null}
      {state === "error" ? (
        <div
          role="alert"
          className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive"
        >
          {i18nT("The requests could not be loaded.")}
        </div>
      ) : null}
      {state === "ready" && requests.length === 0 ? (
        <div className="rounded border border-border bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
          {i18nT(
            "No published app has asked to read this project. When one does, the request waits here for your approval.",
          )}
        </div>
      ) : null}
      {requests.length > 0 ? (
        <div className="rounded-md border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted/30 text-left text-xs uppercase tracking-wide text-muted-foreground">
              <tr>
                <th className="px-4 py-2 font-medium">{i18nT("App")}</th>
                <th className="px-4 py-2 font-medium">{i18nT("Requested by")}</th>
                <th className="px-4 py-2 font-medium">{i18nT("Status")}</th>
                <th className="w-40" />
              </tr>
            </thead>
            <tbody>
              {requests.map((request) => (
                <tr key={request.id} className="border-t border-border">
                  <td className="px-4 py-2">
                    <div className="flex items-center gap-2 font-medium">
                      {request.app_name}
                      <Pill tone="neutral">
                        {request.app_kind === "external"
                          ? i18nT("External app")
                          : i18nT("Hosted app")}
                      </Pill>
                    </div>
                    {request.home_project_name ? (
                      <div className="text-xs text-muted-foreground">
                        {i18nT("Published from {value0}", {
                          value0: request.home_project_name,
                        })}
                      </div>
                    ) : null}
                  </td>
                  <td className="px-4 py-2 text-xs text-muted-foreground">
                    {request.requested_by_name ?? i18nT("Unknown person")}
                    <div>
                      {new Date(request.requested_at).toLocaleDateString(getActiveLocale())}
                    </div>
                  </td>
                  <td className="px-4 py-2">
                    <Pill tone={TONE[request.status]}>{statusLabel[request.status]}</Pill>
                  </td>
                  <td className="px-4 py-2 text-right">
                    <div className="flex justify-end gap-1">
                      {request.status === "pending" ? (
                        <Button
                          size="sm"
                          disabled={busy === request.id}
                          onClick={() => void decide(request, "approve")}
                        >
                          <IconCheck className="mr-1 h-3.5 w-3.5" />
                          {i18nT("Approve")}
                        </Button>
                      ) : null}
                      {request.status !== "revoked" ? (
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={busy === request.id}
                          onClick={() => void decide(request, "revoke")}
                        >
                          <IconX className="mr-1 h-3.5 w-3.5" />
                          {request.status === "pending" ? i18nT("Refuse") : i18nT("Revoke")}
                        </Button>
                      ) : null}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  );
}
