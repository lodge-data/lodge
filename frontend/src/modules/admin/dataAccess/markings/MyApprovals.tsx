import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { defineSourceText as i18nT } from "@/lib/i18n";
import { accessRequest, messageOf } from "../api";
import { markingRequest, keyPath } from "./api";
import { PageControls } from "./PageControls";
import { formatWhen } from "../jobStatus";
import { Pill } from "@/components/ui/pill";
import { ErrorNote, Section } from "@/components/ui/section";

interface OwnApproval {
  approval_id: string;
  floor_id: string;
  project_id: string;
  key_id: string;
  version: number;
  reason: string;
  approved_at: string;
  current: boolean;
}
export function MyMarkingApprovals({ tenantId }: { tenantId: string | null }) {
  const [items, setItems] = useState<OwnApproval[]>([]);
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    void markingRequest<{ items: OwnApproval[]; total: number }>(
      tenantId,
      `/my-approvals?limit=25&offset=${offset}`,
    )
      .then((page) => {
        if (live) {
          setItems(page.items);
          setTotal(page.total);
          setError("");
        }
      })
      .catch((e) => {
        if (live) setError(messageOf(e));
      });
    return () => {
      live = false;
    };
  }, [tenantId, offset, refresh]);
  const withdraw = async (item: OwnApproval) => {
    setBusy(true);
    setError("");
    try {
      await accessRequest(
        { projectId: item.project_id, tenantId },
        `${keyPath(item.key_id)}/sealed-requirements/${item.floor_id}/approvals/${item.approval_id}`,
        "DELETE",
      );
      setRefresh((v) => v + 1);
    } catch (e) {
      setError(messageOf(e));
    } finally {
      setBusy(false);
    }
  };
  if (!total && !error) return null;
  return (
    <div className="rounded-lg ring-1 ring-amber-500/40">
      <Section
        flush
        title={i18nT("Waiting for a second approver")}
        description={i18nT(
          "Removals you approved. Each one finishes when another authorized person approves it too.",
        )}
        actions={total > 0 ? <Pill tone="warn">{total}</Pill> : undefined}
      >
        {error && (
          <div className="px-4 py-3">
            <ErrorNote>{error}</ErrorNote>
          </div>
        )}
        <ul className="max-h-80 divide-y overflow-y-auto">
          {items.map((item) => (
            <li
              key={item.approval_id}
              className="flex items-start gap-3 px-4 py-2.5 text-meta"
            >
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">
                    {i18nT("Restricted record")}
                  </span>
                  <span className="text-xs text-muted-foreground">
                    {formatWhen(item.approved_at)}
                  </span>
                  <Pill tone={item.current ? "good" : "warn"}>
                    {item.current
                      ? i18nT("Current approval")
                      : i18nT("Source or authority changed")}
                  </Pill>
                </div>
                <details className="mt-1 text-xs">
                  <summary className="cursor-pointer text-muted-foreground">
                    {i18nT("Your reason")}
                  </summary>
                  <p className="mt-1 max-h-32 overflow-y-auto whitespace-pre-wrap break-words">
                    {item.reason}
                  </p>
                </details>
              </div>
              <Button
                size="sm"
                variant="outline"
                className="h-7"
                disabled={busy}
                onClick={() => void withdraw(item)}
              >
                {i18nT("Withdraw")}
              </Button>
            </li>
          ))}
        </ul>
        <PageControls offset={offset} total={total} onChange={setOffset} />
      </Section>
    </div>
  );
}
