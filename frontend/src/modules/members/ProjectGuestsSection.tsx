import {
  IconArrowUpRight,
  IconLink,
  IconMailForward,
  IconPlus,
  IconUserCheck,
  IconUserOff,
  IconUserShare,
} from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { ApiRequestError } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useI18n } from "@/lib/i18n";
import {
  guestsApiForTenant,
  type GuestApp,
  type GuestRow,
  type GuestStatus,
} from "@/modules/admin/adminGuestsApi";
import {
  InviteProjectGuestDialog,
  LinkProjectGuestDialog,
} from "./ProjectGuestDialogs";

interface Props {
  projectId: string;
  tenantId: string | null;
}

function StatusPill({ status }: { status: GuestStatus }) {
  const { t: i18nT } = useI18n();
  if (status === "active") {
    return (
      <span className="inline-flex items-center rounded bg-emerald-500/10 px-1.5 py-0.5 text-caption font-medium text-emerald-700 dark:text-emerald-400">
        {i18nT("Active")}
      </span>
    );
  }
  if (status === "suspended") {
    return (
      <span className="inline-flex items-center rounded bg-destructive/10 px-1.5 py-0.5 text-caption font-medium text-destructive">
        {i18nT("Suspended")}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center rounded border selection-tint px-1.5 py-0.5 text-caption font-medium text-muted-foreground">
      {i18nT("Invited")}
    </span>
  );
}

/**
 * Project-scoped Guests section on ProjectMembersPage.
 *
 * Guests are tenant-scoped principals who read through published guest-link
 * apps rather than holding Lodge workspace roles. Showing them in their own
 * section below Group access gives project admins visibility into outside
 * people linked to records in this project without confusing them with
 * workspace members.
 */
export function ProjectGuestsSection({ projectId, tenantId }: Props) {
  const { t: i18nT } = useI18n();
  const { can } = useAdminCan();
  const canRead = can("tenant.user.read");
  const canManage = can("tenant.user.manage");
  const guestsApi = useMemo(
    () => (tenantId ? guestsApiForTenant(tenantId) : null),
    [tenantId],
  );

  const [scope, setScope] = useState<"project" | "org">("project");
  const [projectGuests, setProjectGuests] = useState<GuestRow[]>([]);
  const [orgGuests, setOrgGuests] = useState<GuestRow[]>([]);
  const [orgTotal, setOrgTotal] = useState(0);
  const [projectApps, setProjectApps] = useState<GuestApp[]>([]);
  const [loadState, setLoadState] = useState<
    "loading" | "ready" | "forbidden" | "error"
  >("loading");
  const [error, setError] = useState<string | null>(null);
  const [inviteOpen, setInviteOpen] = useState(false);
  const [linkingGuest, setLinkingGuest] = useState<GuestRow | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    if (!guestsApi || !canRead) return;
    setError(null);
    try {
      const [scopedRes, orgRes, appsRes] = await Promise.all([
        guestsApi.list({ project_id: projectId, limit: 100 }),
        guestsApi.list({ limit: 100 }),
        guestsApi.apps(),
      ]);
      setProjectGuests(scopedRes.items);
      setOrgGuests(orgRes.items);
      setOrgTotal(orgRes.total);
      setProjectApps(appsRes.filter((app) => app.project_id === projectId));
      setLoadState("ready");
    } catch (cause) {
      if (
        cause instanceof ApiRequestError &&
        (cause.status === 403 || cause.status === 404)
      ) {
        setLoadState("forbidden");
        return;
      }
      setError(extractErrorMessage(cause, i18nT("Unable to load guests")));
      setLoadState("error");
    }
  }, [canRead, guestsApi, i18nT, projectId]);

  useEffect(() => {
    if (!canRead || !guestsApi) {
      setLoadState("forbidden");
      return;
    }
    void refresh();
  }, [canRead, guestsApi, refresh]);

  const sendSignInLink = async (guest: GuestRow) => {
    if (!guestsApi || projectApps.length === 0) return;
    setBusyId(guest.id);
    try {
      await guestsApi.sendLink(guest.id, projectApps[0].id);
      toast.success(
        i18nT("Sent sign-in link to {value0}", {
          value0: guest.email ?? guest.display_name,
        }),
      );
    } catch (cause) {
      toast.error(extractErrorMessage(cause, i18nT("Could not send link")));
    } finally {
      setBusyId(null);
    }
  };

  const toggleSuspend = async (guest: GuestRow) => {
    if (!guestsApi) return;
    setBusyId(guest.id);
    try {
      if (guest.status === "suspended") {
        await guestsApi.reinstate(guest.id);
        toast.success(
          i18nT("Reinstated {value0}", {
            value0: guest.display_name || guest.email || guest.id,
          }),
        );
      } else {
        await guestsApi.suspend(guest.id, null);
        toast.success(
          i18nT("Suspended {value0}", {
            value0: guest.display_name || guest.email || guest.id,
          }),
        );
      }
      await refresh();
    } catch (cause) {
      toast.error(extractErrorMessage(cause, i18nT("Could not update guest")));
    } finally {
      setBusyId(null);
    }
  };

  if (!canRead || !guestsApi || loadState === "forbidden") return null;

  const rows = scope === "project" ? projectGuests : orgGuests;
  const projectLinksById = new Map(
    projectGuests.map((g) => [g.id, g.project_links ?? []]),
  );

  return (
    <section className="mt-6" aria-label={i18nT("Guests")} data-testid="project-guests-section">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <IconUserShare size={16} className="text-muted-foreground" />
          <h2 className="text-sm font-semibold">{i18nT("Guests")}</h2>
          <span className="rounded-full bg-foreground/[0.08] px-1.5 py-0.5 text-caption font-semibold tabular-nums text-foreground">
            {projectGuests.length}
          </span>
          {orgTotal > projectGuests.length && (
            <div
              role="tablist"
              aria-label={i18nT("Guest scope")}
              className="ml-1 inline-flex items-center gap-0.5 rounded-md border border-border/70 bg-muted/60 p-0.5"
            >
              <button
                type="button"
                role="tab"
                aria-selected={scope === "project"}
                onClick={() => setScope("project")}
                className={`rounded px-2 py-0.5 text-caption font-medium transition-colors ${
                  scope === "project"
                    ? "border selection-glass text-foreground"
                    : "border border-transparent text-muted-foreground hover:text-foreground"
                }`}
              >
                {i18nT("This project")}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={scope === "org"}
                onClick={() => setScope("org")}
                className={`rounded px-2 py-0.5 text-caption font-medium transition-colors ${
                  scope === "org"
                    ? "border selection-glass text-foreground"
                    : "border border-transparent text-muted-foreground hover:text-foreground"
                }`}
              >
                {i18nT("All org ({count})", { count: orgTotal })}
              </button>
            </div>
          )}
        </div>

        <div className="flex items-center gap-2">
          <Link
            to="/admin/guests"
            className="inline-flex items-center gap-1 text-xs font-medium text-muted-foreground hover:text-foreground"
          >
            {i18nT("All guests")}
            <IconArrowUpRight size={13} />
          </Link>
          {canManage && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => setInviteOpen(true)}
              className="rounded-md"
            >
              <IconPlus size={14} className="mr-1" />
              {i18nT("Invite guest")}
            </Button>
          )}
        </div>
      </div>

      {error && (
        <div className="mb-3 rounded-md border border-destructive/40 bg-destructive/10 p-2.5 text-xs text-destructive">
          {error}
        </div>
      )}

      {loadState === "loading" ? (
        <div className="text-xs text-muted-foreground">{i18nT("Loading…")}</div>
      ) : rows.length === 0 ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-card px-4 py-3 text-xs text-muted-foreground">
          <span>
            {orgTotal > 0
              ? i18nT(
                  "No guests are linked to records in this project yet. Switch to All org to link an existing guest, or invite a new one.",
                )
              : i18nT(
                  "No guests yet. Guests sign in only through published apps and see records linked to them.",
                )}
          </span>
          {orgTotal > 0 && scope === "project" && (
            <Button
              type="button"
              size="xs"
              variant="outline"
              onClick={() => setScope("org")}
              className="rounded-md"
            >
              {i18nT("Show all {count} org guests", { count: orgTotal })}
            </Button>
          )}
        </div>
      ) : (
        <div className="overflow-x-auto rounded-md border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted/30">
              <tr className="text-left">
                <th className="px-4 py-2 font-medium">{i18nT("Guest")}</th>
                <th className="px-4 py-2 font-medium">{i18nT("Status")}</th>
                <th className="px-4 py-2 font-medium">
                  {i18nT("Linked records")}
                </th>
                <th className="w-28" />
              </tr>
            </thead>
            <tbody>
              {rows.map((guest) => {
                const links = projectLinksById.get(guest.id) ?? [];
                const isBusy = busyId === guest.id;
                return (
                  <tr key={guest.id} className="border-t border-border">
                    <td className="px-4 py-2">
                      <div className="font-medium">
                        {guest.display_name || guest.email || guest.id}
                      </div>
                      {guest.email && guest.display_name && (
                        <div className="text-xs text-muted-foreground">
                          {guest.email}
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-2">
                      <StatusPill status={guest.status} />
                    </td>
                    <td className="px-4 py-2">
                      {links.length > 0 ? (
                        <div className="flex flex-wrap items-center gap-1">
                          {links.map((link) => (
                            <span
                              key={link.id}
                              className="inline-flex items-center gap-1 rounded border selection-tint px-1.5 py-0.5 text-caption text-foreground"
                            >
                              {link.entity_name ?? link.entity_id}
                              {link.status === "pending" && (
                                <span className="text-muted-foreground">
                                  ({i18nT("pending")})
                                </span>
                              )}
                            </span>
                          ))}
                        </div>
                      ) : (
                        <span className="text-xs text-muted-foreground">
                          {i18nT("Not linked to this project")}
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right">
                      {canManage && (
                        <div className="inline-flex items-center gap-1">
                          <LightweightTooltip label={i18nT("Link to record")}>
                            <Button
                              type="button"
                              size="icon-xs"
                              variant="ghost"
                              disabled={isBusy}
                              aria-label={i18nT("Link {value0} to a record", {
                                value0: guest.display_name || guest.email || guest.id,
                              })}
                              onClick={() => setLinkingGuest(guest)}
                            >
                              <IconLink size={14} />
                            </Button>
                          </LightweightTooltip>
                          {projectApps.length > 0 && guest.status !== "suspended" && (
                            <LightweightTooltip
                              label={i18nT("Send sign-in link for {value0}", {
                                value0: projectApps[0].name,
                              })}
                            >
                              <Button
                                type="button"
                                size="icon-xs"
                                variant="ghost"
                                disabled={isBusy}
                                aria-label={i18nT("Send sign-in link to {value0}", {
                                  value0: guest.display_name || guest.email || guest.id,
                                })}
                                onClick={() => void sendSignInLink(guest)}
                              >
                                <IconMailForward size={14} />
                              </Button>
                            </LightweightTooltip>
                          )}
                          <LightweightTooltip
                            label={
                              guest.status === "suspended"
                                ? i18nT("Reinstate guest")
                                : i18nT("Suspend guest")
                            }
                          >
                            <Button
                              type="button"
                              size="icon-xs"
                              variant="ghost"
                              disabled={isBusy}
                              aria-label={
                                guest.status === "suspended"
                                  ? i18nT("Reinstate {value0}", {
                                      value0: guest.display_name || guest.email || guest.id,
                                    })
                                  : i18nT("Suspend {value0}", {
                                      value0: guest.display_name || guest.email || guest.id,
                                    })
                              }
                              onClick={() => void toggleSuspend(guest)}
                            >
                              {guest.status === "suspended" ? (
                                <IconUserCheck size={14} />
                              ) : (
                                <IconUserOff size={14} />
                              )}
                            </Button>
                          </LightweightTooltip>
                        </div>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {inviteOpen && (
        <InviteProjectGuestDialog
          projectId={projectId}
          guestsApi={guestsApi}
          projectApps={projectApps}
          onClose={() => setInviteOpen(false)}
          onInvited={(linkedToProject) => {
            if (!linkedToProject) setScope("org");
            void refresh();
          }}
        />
      )}

      {linkingGuest && (
        <LinkProjectGuestDialog
          projectId={projectId}
          guest={linkingGuest}
          guestsApi={guestsApi}
          onClose={() => setLinkingGuest(null)}
          onLinked={() => void refresh()}
        />
      )}
    </section>
  );
}
