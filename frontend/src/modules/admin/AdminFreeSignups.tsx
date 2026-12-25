import {
  IconCheck,
  IconCopy,
  IconRefresh,
  IconUserCheck,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import { DataTable, type DataTableColumn } from "@/components/admin/DataTable";
import { Button } from "@/components/ui/button";
import { useConfirm } from "@/providers/ConfirmProvider";
import { ActionTooltip } from "./UserManagementComponents";
import { AdminSignupReferrals } from "./AdminSignupReferrals";
import { AdminPageHeader } from "./adminUxControls";
import {
  defineSourceText,
  defineText,
  getActiveLocale,
  useI18n,
} from "@/lib/i18n";
import {
  acceptFreeSignup,
  listVerifiedFreeSignups,
  type FreeSignupRequest,
} from "./freeSignupApi";

interface SetupFallback {
  email: string;
  url: string;
  expiresAt: string;
}

export function AdminFreeSignups() {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [requests, setRequests] = useState<FreeSignupRequest[]>([]);
  const [loading, setLoading] = useState(false);
  const [acceptingId, setAcceptingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [setupFallback, setSetupFallback] = useState<SetupFallback | null>(
    null,
  );

  /** Bumped by Refresh so the referral counts reload with the requests. */
  const [refreshes, setRefreshes] = useState(0);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setRequests(await listVerifiedFreeSignups());
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load verified signup requests"),
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function accept(request: FreeSignupRequest) {
    if (
      !(await confirm({
        title: defineText("Accept {value0}?", { value0: request.email }),
        description: defineText(
          "This immediately creates a managed organization without a card: the tenant, administrator account and first project. Lodge invoices it by hand. The applicant gets a password setup link by email.",
        ),
        confirmLabel: defineSourceText("Accept and provision"),
      }))
    ) {
      return;
    }

    setAcceptingId(request.id);
    try {
      const response = await acceptFreeSignup(request.id);
      setRequests((current) =>
        current.filter((item) => item.id !== request.id),
      );
      if (response.setup_email_sent) {
        setSetupFallback(null);
        toast.success(
          i18nT("Workspace created and setup link emailed to {value0}", {
            value0: request.email,
          }),
        );
      } else if (response.setup_path) {
        setSetupFallback({
          email: request.email,
          url: new URL(response.setup_path, window.location.origin).toString(),
          expiresAt: response.setup_expires_at,
        });
        toast.error(
          response.setup_email_error
            ? i18nT("Workspace created, but email delivery failed: {value0}", {
                value0: response.setup_email_error,
              })
            : i18nT("Workspace created, but the setup link was not emailed"),
        );
      }
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Acceptance failed"),
      );
    } finally {
      setAcceptingId(null);
    }
  }

  async function copyFallback() {
    if (!setupFallback) return;
    try {
      await navigator.clipboard.writeText(setupFallback.url);
      toast.success(i18nT("Password setup link copied"));
    } catch {
      toast.message(i18nT("Password setup link ready"), {
        description: setupFallback.url,
      });
    }
  }

  const columns: DataTableColumn<FreeSignupRequest>[] = [
    {
      key: "applicant",
      header: defineSourceText("Applicant"),
      className: "w-64",
      cell: (request) => (
        <div className="min-w-0">
          <div className="truncate font-medium text-foreground">
            {request.email}
          </div>
          <div className="truncate text-muted-foreground">
            {request.display_name}
          </div>
        </div>
      ),
    },
    {
      key: "organization",
      header: defineSourceText("Organization"),
      className: "w-64",
      cell: (request) => (
        <div className="min-w-0">
          <div className="truncate text-foreground">{request.company}</div>
          <div className="truncate text-muted-foreground">
            {request.role} · {request.team_size} · {request.country_code}
          </div>
        </div>
      ),
    },
    {
      key: "workflow",
      header: defineSourceText("Intended workflow"),
      className: "w-[28rem] max-w-[28rem]",
      cell: (request) => (
        <p className="line-clamp-2 whitespace-normal leading-4 text-foreground">
          {request.intended_workflow}
        </p>
      ),
    },
    {
      key: "verified",
      header: defineSourceText("Verified"),
      className: "w-44",
      cell: (request) => (
        <div>
          <div>
            {request.verified_at
              ? new Date(request.verified_at).toLocaleString(getActiveLocale())
              : i18nT("Verification time unavailable")}
          </div>
          <div className="text-muted-foreground">
            {i18nT("Terms {value0}", { value0: request.terms_version })}
          </div>
        </div>
      ),
    },
  ];

  return (
    <div className="flex h-full min-h-0 flex-col gap-3 p-4">
      <AdminPageHeader
        icon={<IconUserCheck />}
        title={i18nT("Signup requests")}
        description={i18nT(
          "Verified signups that have not saved a card. Accepting one creates a managed organization that Lodge invoices by hand.",
        )}
        actions={
          <ActionTooltip label={defineSourceText("Refresh")}>
            <Button
              variant="outline"
              size="icon"
              aria-label={i18nT("Refresh verified signup requests")}
              disabled={loading}
              onClick={() => {
                setRefreshes((count) => count + 1);
                void load();
              }}
            >
              <IconRefresh
                size={16}
                className={loading ? "animate-spin" : ""}
              />
            </Button>
          </ActionTooltip>
        }
      />

      <div className="flex items-center gap-2 border-y border-border py-1.5 text-xs">
        <span className="font-mono font-semibold text-foreground">
          {requests.length}
        </span>
        <span className="text-muted-foreground">
          {i18nT("verified requests awaiting review")}
        </span>
      </div>

      {error ? (
        <div className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error}
        </div>
      ) : null}

      {setupFallback ? (
        <div className="flex items-center gap-3 rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm dark:border-amber-900 dark:bg-amber-950/30">
          <div className="min-w-0 flex-1">
            <div className="font-medium">
              {i18nT("Setup email failed for {value0}", {
                value0: setupFallback.email,
              })}
            </div>
            <div className="truncate text-xs text-muted-foreground">
              {i18nT("Manual setup link expires {value0}", {
                value0: new Date(setupFallback.expiresAt).toLocaleString(
                  getActiveLocale(),
                ),
              })}
            </div>
          </div>
          <Button
            variant="outline"
            size="sm"
            onClick={() => void copyFallback()}
          >
            <IconCopy size={14} />
            {i18nT("Copy link")}
          </Button>
        </div>
      ) : null}

      <div className="min-h-0 flex-1 rounded border bg-card">
        <DataTable
          columns={columns}
          rows={requests}
          rowKey={(request) => request.id}
          loading={loading}
          emptyState={i18nT("No verified requests awaiting review")}
          rowActions={(request) => (
            <Button
              size="sm"
              disabled={acceptingId !== null}
              onClick={() => void accept(request)}
            >
              <IconCheck size={14} />
              {acceptingId === request.id
                ? i18nT("Provisioning…")
                : i18nT("Accept")}
            </Button>
          )}
        />
      </div>

      <AdminSignupReferrals refreshKey={refreshes} />
    </div>
  );
}
