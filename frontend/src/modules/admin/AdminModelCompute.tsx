import { IconBan, IconKey, IconPencil, IconPlugConnected, IconPlus, IconRefresh } from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { formatDateTime } from "@/lib/format";
import { defineText, useI18n } from "@/lib/i18n";
import { useAdminTenantTarget } from "@/hooks/useAdminTenantTarget";
import { useConfirm } from "@/providers/ConfirmProvider";
import { formatMicroUsd } from "@/modules/models/format";
import { ComputeBudgetWalkthrough } from "./ComputeBudgetWalkthrough";
import { ConnectMachineWalkthrough } from "./ConnectMachineWalkthrough";
import {
  disableRunner,
  enableStandardModels,
  listComputePolicies,
  listComputeProfiles,
  listRunners,
  profileRunnerLabel,
  rotateRunnerToken,
  type ComputePolicyRow,
  type ComputeProfileRow,
  type IssuedModelRunner,
  type ModelRunnerRow,
} from "./modelComputeAdminApi";
import { InstallRunnerDialog } from "./ModelRunnerDialogs";

function IconAction({
  label,
  onClick,
  children,
  testId,
}: {
  label: string;
  onClick: () => void;
  children: React.ReactNode;
  testId?: string;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button size="icon-sm" variant="ghost" aria-label={label} onClick={onClick} data-testid={testId}>
          {children}
        </Button>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  );
}

/** Customer GPU machines, the GPU groups people pick to run models, and the compute budget. */
export function AdminModelCompute() {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const { tenants, tenantId, setTenantId, error: tenantError } = useAdminTenantTarget(null);
  const [runners, setRunners] = useState<ModelRunnerRow[]>([]);
  const [profiles, setProfiles] = useState<ComputeProfileRow[]>([]);
  const [policies, setPolicies] = useState<ComputePolicyRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  /** null: closed; "" opens on a new group; an id opens on that group. */
  const [connectGroup, setConnectGroup] = useState<string | null>(null);
  const [issued, setIssued] = useState<IssuedModelRunner | null>(null);
  const [budgetOpen, setBudgetOpen] = useState(false);
  const [enablingModels, setEnablingModels] = useState(false);

  const load = useCallback(async () => {
    if (!tenantId) return;
    setLoading(true);
    setError(null);
    try {
      const [runnerRows, profileRows, policyRows] = await Promise.all([
        listRunners(tenantId),
        listComputeProfiles(tenantId),
        listComputePolicies(tenantId),
      ]);
      setRunners(runnerRows);
      setProfiles(profileRows);
      setPolicies(policyRows);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : i18nT("Failed to load model compute"));
    } finally {
      setLoading(false);
    }
  }, [i18nT, tenantId]);

  useEffect(() => {
    void load();
  }, [load]);

  const tenantPolicy = policies.find((row) => row.project_id === null) ?? null;
  const groups = useMemo(
    () => profiles.filter((row) => row.enabled && row.provider === "self_hosted"),
    [profiles],
  );
  const groupsByLabel = useMemo(
    () => new Map(groups.map((row) => [profileRunnerLabel(row), row])),
    [groups],
  );
  const allowed = new Set(policies.flatMap((row) => row.allowed_profile_ids));

  function machinesOnline(group: ComputeProfileRow): string {
    const label = profileRunnerLabel(group);
    const members = runners.filter((row) => row.enabled && row.labels.includes(label));
    return i18nT("{value0} of {value1, plural, one {# machine} other {# machines}} online", {
      value0: members.filter((row) => row.online).length,
      value1: members.length,
    });
  }

  async function disable(row: ModelRunnerRow) {
    const ok = await confirm({
      title: i18nT("Disable this runner?"),
      description: defineText(
        "{value0} stops receiving work at once. A run it is executing fails when its lease expires.",
        { value0: row.name },
      ),
      confirmLabel: i18nT("Disable"),
    });
    if (!ok) return;
    try {
      await disableRunner(tenantId, row.id);
      toast.success(i18nT("Runner disabled"));
      void load();
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : i18nT("Disable failed"));
    }
  }

  async function rotate(row: ModelRunnerRow) {
    const ok = await confirm({
      title: i18nT("Replace this runner's token?"),
      description: defineText(
        "The current token for {value0} stops working at once. Run the install command on the machine again and paste the new token.",
        { value0: row.name },
      ),
      confirmLabel: i18nT("Replace token"),
    });
    if (!ok) return;
    try {
      setIssued(await rotateRunnerToken(tenantId, row.id));
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : i18nT("Token replacement failed"));
    }
  }

  async function enableModels() {
    setEnablingModels(true);
    try {
      await enableStandardModels(tenantId);
      toast.success(i18nT("Standard models enabled"));
    } catch (reason) {
      toast.error(reason instanceof Error ? reason.message : i18nT("Could not enable standard models"));
    } finally {
      setEnablingModels(false);
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="admin-model-compute">
      <div className="flex h-10 shrink-0 items-center gap-2 border-b px-3">
        <span className="min-w-0 flex-1 truncate text-sm font-semibold">{i18nT("Model compute")}</span>
        {tenants.length > 1 ? (
          <select
            className="h-7 max-w-[14rem] rounded border border-input bg-background px-2 text-xs"
            value={tenantId}
            onChange={(event) => setTenantId(event.target.value)}
            aria-label={i18nT("Tenant")}
          >
            {tenants.map((tenant) => (
              <option key={tenant.id} value={tenant.id}>
                {tenant.name}
              </option>
            ))}
          </select>
        ) : null}
        <IconAction label={i18nT("Refresh")} onClick={() => void load()}>
          <IconRefresh className={loading ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"} />
        </IconAction>
      </div>
      {error || tenantError ? (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error ?? tenantError}
        </div>
      ) : null}
      {!tenantId && !tenantError ? (
        <div className="p-3 text-xs text-muted-foreground">{i18nT("Loading tenants…")}</div>
      ) : null}
      <div className="min-h-0 flex-1 overflow-auto p-3 text-xs">
        <section className="mb-3 flex items-center gap-2 border-b pb-3">
          <span className="min-w-0 flex-1 font-semibold">{i18nT("Standard models")}</span>
          <Button size="sm" variant="outline" disabled={!tenantId || enablingModels} onClick={() => void enableModels()}>
            {enablingModels ? i18nT("Enabling…") : i18nT("Enable")}
          </Button>
        </section>
        <section className="grid gap-2">
          <div className="flex h-7 items-center gap-2">
            <h2 className="min-w-0 flex-1 font-semibold">{i18nT("GPU machines")}</h2>
            <Button
              size="sm"
              disabled={!tenantId}
              onClick={() => setConnectGroup(groups[0]?.id ?? "")}
              data-testid="connect-machine"
            >
              <IconPlugConnected className="h-3.5 w-3.5" />
              {i18nT("Connect a GPU machine")}
            </Button>
          </div>
          <table className="w-full table-fixed text-left" data-testid="model-runners-table">
            <thead className="text-muted-foreground">
              <tr className="border-b">
                <th className="w-[22%] py-1.5 pr-2 font-medium">{i18nT("Machine")}</th>
                <th className="w-[22%] py-1.5 pr-2 font-medium">{i18nT("GPU group")}</th>
                <th className="w-[22%] py-1.5 pr-2 font-medium">{i18nT("Status")}</th>
                <th className="w-[20%] py-1.5 pr-2 font-medium">{i18nT("Token")}</th>
                <th className="w-[14%] py-1.5" />
              </tr>
            </thead>
            <tbody>
              {runners.length === 0 && !loading ? (
                <tr>
                  <td colSpan={5} className="py-6 text-center text-muted-foreground">
                    {i18nT("No machines yet. Connect a Linux machine with a GPU to run models on it.")}
                  </td>
                </tr>
              ) : null}
              {runners.map((row) => (
                <tr key={row.id} className="border-b align-top">
                  <td className="truncate py-2 pr-2 font-medium" title={row.name}>
                    {row.name}
                  </td>
                  <td className="truncate py-2 pr-2" title={row.labels.join(" ")}>
                    {row.labels.some((label) => groupsByLabel.has(label)) ? (
                      row.labels
                        .flatMap((label) => groupsByLabel.get(label)?.display_name ?? [])
                        .join(", ")
                    ) : (
                      <span className="text-amber-700 dark:text-amber-300">
                        {i18nT("In no GPU group")}
                      </span>
                    )}
                  </td>
                  <td className="py-2 pr-2">
                    {!row.enabled
                      ? i18nT("Disabled")
                      : row.online
                        ? i18nT("Online")
                        : row.last_seen_at
                          ? i18nT("Last seen {value0}", {
                              value0: formatDateTime(row.last_seen_at),
                            })
                          : i18nT("Never connected")}
                    {row.last_seen_version ? (
                      <span className="block text-caption text-muted-foreground">
                        {i18nT("Version {value0}", { value0: row.last_seen_version })}
                      </span>
                    ) : null}
                  </td>
                  <td className="py-2 pr-2 font-mono">{row.token_prefix}…</td>
                  <td className="py-2 text-right">
                    {row.enabled ? (
                      <>
                        <IconAction label={i18nT("Replace token")} onClick={() => void rotate(row)}>
                          <IconKey className="h-3.5 w-3.5" />
                        </IconAction>
                        <IconAction
                          label={i18nT("Disable runner")}
                          onClick={() => void disable(row)}
                          testId={`disable-runner-${row.name}`}
                        >
                          <IconBan className="h-3.5 w-3.5" />
                        </IconAction>
                      </>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
        <section className="mt-6 grid gap-2">
          <div className="flex h-7 items-center gap-2">
            <h2 className="min-w-0 flex-1 font-semibold">{i18nT("GPU groups and compute profiles")}</h2>
          </div>
          <table className="w-full table-fixed text-left" data-testid="compute-profiles-table">
            <thead className="text-muted-foreground">
              <tr className="border-b">
                <th className="w-[26%] py-1.5 pr-2 font-medium">{i18nT("Profile")}</th>
                <th className="w-[26%] py-1.5 pr-2 font-medium">{i18nT("Runs on")}</th>
                <th className="w-[18%] py-1.5 pr-2 font-medium">{i18nT("Cost per hour")}</th>
                <th className="w-[20%] py-1.5 pr-2 font-medium">{i18nT("Projects")}</th>
                <th className="w-[10%] py-1.5" />
              </tr>
            </thead>
            <tbody>
              {profiles.length === 0 && !loading ? (
                <tr>
                  <td colSpan={5} className="py-6 text-center text-muted-foreground">
                    {i18nT("No compute profiles yet. Connecting a GPU machine creates its group.")}
                  </td>
                </tr>
              ) : null}
              {profiles.map((row) => (
                <tr key={row.id} className="border-b">
                  <td className="truncate py-2 pr-2 font-medium" title={row.display_name}>
                    {row.display_name}
                  </td>
                  <td className="truncate py-2 pr-2">
                    {row.provider === "self_hosted"
                      ? machinesOnline(row)
                      : i18nT("Azure ML {value0}", { value0: row.instance_type })}
                  </td>
                  <td className="py-2 pr-2">{formatMicroUsd(row.hourly_rate_microusd)}</td>
                  <td className="py-2 pr-2">
                    {!row.enabled
                      ? i18nT("Disabled")
                      : allowed.has(row.id)
                        ? i18nT("Allowed")
                        : i18nT("Not in any policy")}
                  </td>
                  <td className="py-2 text-right">
                    {row.enabled && row.provider === "self_hosted" ? (
                      <IconAction
                        label={i18nT("Add a machine to this group")}
                        onClick={() => setConnectGroup(row.id)}
                        testId={`add-machine-${row.name}`}
                      >
                        <IconPlus className="h-3.5 w-3.5" />
                      </IconAction>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
        <section className="mt-6 grid gap-2" data-testid="compute-budget">
          <div className="flex h-7 items-center gap-2">
            <h2 className="min-w-0 flex-1 font-semibold">{i18nT("Budget")}</h2>
            {tenantPolicy ? (
              <IconAction
                label={i18nT("Edit budget")}
                onClick={() => setBudgetOpen(true)}
                testId="edit-compute-budget"
              >
                <IconPencil className="h-3.5 w-3.5" />
              </IconAction>
            ) : null}
          </div>
          <p className="border-y py-2 text-muted-foreground">
            {tenantPolicy
              ? i18nT(
                  "{value0} a month · at most {value1} a run · {value2, plural, one {# run} other {# runs}} at once, {value3} on a GPU",
                  {
                    value0: formatMicroUsd(tenantPolicy.monthly_budget_microusd),
                    value1: formatMicroUsd(tenantPolicy.per_run_limit_microusd),
                    value2: tenantPolicy.max_concurrent_runs,
                    value3: tenantPolicy.max_concurrent_gpu_runs,
                  },
                )
              : i18nT("No budget yet. You set it when you connect the first machine.")}
          </p>
        </section>
      </div>
      {connectGroup !== null ? (
        <ConnectMachineWalkthrough
          tenantId={tenantId}
          runners={runners}
          groups={groups}
          tenantPolicy={tenantPolicy}
          initialGroupId={connectGroup || null}
          onClose={() => setConnectGroup(null)}
          onConnected={(connected) => {
            setConnectGroup(null);
            setIssued(connected.runner);
          }}
        />
      ) : null}
      <InstallRunnerDialog
        tenantId={tenantId}
        issued={issued}
        onClose={() => {
          setIssued(null);
          void load();
        }}
      />
      {budgetOpen && tenantPolicy ? (
        <ComputeBudgetWalkthrough
          tenantId={tenantId}
          policy={tenantPolicy}
          onClose={() => setBudgetOpen(false)}
          onSaved={() => void load()}
        />
      ) : null}
    </div>
  );
}
