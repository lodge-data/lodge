import { useCallback, useEffect, useState } from "react";

import { DataTable, type DataTableColumn } from "@/components/admin/DataTable";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { listSignupReferrals, type SignupReferralCount } from "./freeSignupApi";

/**
 * Self-serve signups counted by the organization and app whose "Built with
 * Lodge" badge brought them, with how many became an organization.
 */
export function AdminSignupReferrals({ refreshKey }: { refreshKey: number }) {
  const { t: i18nT } = useI18n();
  const [rows, setRows] = useState<SignupReferralCount[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setRows(await listSignupReferrals());
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load signup referrals"),
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  const columns: DataTableColumn<SignupReferralCount>[] = [
    {
      key: "app",
      header: defineSourceText("Referring app"),
      className: "w-72",
      cell: (row) =>
        row.referral_status === "resolved" ? (
          <div className="min-w-0">
            <div className="truncate text-foreground">
              {row.app_name ?? i18nT("Deleted app")}
            </div>
            <div className="truncate text-muted-foreground">
              {row.tenant_name ?? i18nT("Deleted organization")}
            </div>
          </div>
        ) : (
          <span className="text-muted-foreground">
            {i18nT("Unknown referral code")}
          </span>
        ),
    },
    {
      key: "signups",
      header: defineSourceText("Signups"),
      className: "w-24 text-right font-mono",
      cell: (row) => row.signups,
    },
    {
      key: "provisioned",
      header: defineSourceText("Organizations created"),
      className: "w-40 text-right font-mono",
      cell: (row) => row.provisioned,
    },
  ];

  return (
    <section className="flex max-h-64 min-h-0 flex-col gap-1.5" aria-label={i18nT("Signups by referring app")}>
      <h2 className="text-xs font-semibold text-foreground">
        {i18nT("Signups by referring app")}
      </h2>
      {error ? (
        <div className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error}
        </div>
      ) : null}
      <div className="min-h-0 flex-1 overflow-auto rounded border bg-card">
        <DataTable
          columns={columns}
          rows={rows}
          rowKey={(row) =>
            `${row.referral_status}:${row.referral_tenant_id ?? ""}:${row.referral_app_workspace_id ?? ""}`
          }
          loading={loading}
          emptyState={i18nT("No signups from a shared app yet")}
        />
      </div>
    </section>
  );
}
