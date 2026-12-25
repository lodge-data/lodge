import { useState } from "react";
import { IconPlugConnected } from "@tabler/icons-react";

import { extractErrorMessage } from "@/api/response";
import {
  ConfigurationFieldLabel,
  ConfigurationWalkthrough,
} from "@/components/workbench/ConfigurationWalkthrough";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import { formatMicroUsd, usdToMicroUsd as usd } from "@/modules/models/format";
import {
  connectMachine,
  profileRunnerLabel,
  runnerSlug,
  validRunnerName,
  type ComputePolicyRow,
  type ComputeProfileRow,
  type ConnectedMachine,
  type ModelRunnerRow,
} from "./modelComputeAdminApi";

const selectClass =
  "h-8 w-full rounded border border-input bg-background px-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring";

type StepId = "machine" | "group" | "budget" | "review";

/** Guided setup for a customer GPU machine: name it, choose or create its GPU group,
 * set the first budget when there is none, review, then connect. */
export function ConnectMachineWalkthrough({
  tenantId,
  runners,
  groups,
  tenantPolicy,
  initialGroupId,
  onClose,
  onConnected,
}: {
  tenantId: string;
  runners: ModelRunnerRow[];
  /** Enabled self-hosted profiles. */
  groups: ComputeProfileRow[];
  tenantPolicy: ComputePolicyRow | null;
  initialGroupId: string | null;
  onClose: () => void;
  onConnected: (connected: ConnectedMachine) => void;
}) {
  const { t: i18nT } = useI18n();
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [machineName, setMachineName] = useState("");
  const [groupId, setGroupId] = useState<string>(initialGroupId ?? groups[0]?.id ?? "");
  const [joinExisting, setJoinExisting] = useState(initialGroupId !== null || groups.length > 0);
  const [groupName, setGroupName] = useState("");
  const [rate, setRate] = useState(1);
  const [hours, setHours] = useState(4);
  const [gpus, setGpus] = useState(1);
  const [monthly, setMonthly] = useState(500);
  const [perRun, setPerRun] = useState(50);

  const runnerName = runnerSlug(machineName);
  const runnerTaken = runners.some((row) => row.name === runnerName);
  const label = runnerSlug(groupName);
  const labelTaken = groups.some((row) => profileRunnerLabel(row) === label);
  const existingGroup = joinExisting ? groups.find((row) => row.id === groupId) ?? null : null;
  const needsBudget = tenantPolicy === null;
  const stepIds: StepId[] = ["machine", "group", ...(needsBudget ? (["budget"] as const) : []), "review"];
  const stepLabels: Record<StepId, string> = {
    machine: i18nT("Machine"),
    group: i18nT("GPU group"),
    budget: i18nT("Budget"),
    review: i18nT("Review"),
  };
  const steps = stepIds.map((id) => stepLabels[id]);
  const stepId = stepIds[step];

  const machineValid = validRunnerName(runnerName) && !runnerTaken;
  const groupValid = joinExisting
    ? existingGroup !== null
    : groupName.trim().length > 0 &&
      validRunnerName(label) &&
      !labelTaken &&
      rate > 0 &&
      hours >= 1 / 60 &&
      hours <= 168 &&
      Number.isInteger(gpus) &&
      gpus >= 0 &&
      gpus <= 8;
  const budgetValid = monthly > 0 && perRun > 0 && perRun <= monthly;
  const canContinue = { machine: machineValid, group: groupValid, budget: budgetValid, review: true }[stepId];

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const connected = await connectMachine(tenantId, {
        runnerName,
        profileId: existingGroup?.id ?? null,
        newGroup: existingGroup
          ? null
          : {
              displayName: groupName.trim(),
              label,
              hourlyRateMicrousd: usd(rate),
              maxRuntimeSeconds: Math.round(hours * 3600),
              gpus,
            },
        budget: needsBudget ? { monthlyMicrousd: usd(monthly), perRunMicrousd: usd(perRun) } : null,
      });
      onConnected(connected);
    } catch (failure) {
      setError(extractErrorMessage(failure, i18nT("Could not connect the machine.")));
    } finally {
      setBusy(false);
    }
  }

  return (
    <ConfigurationWalkthrough
      open
      onOpenChange={(open) => !open && onClose()}
      title={i18nT("Connect a GPU machine")}
      steps={steps}
      step={step}
      busy={busy}
      error={error}
      canContinue={canContinue}
      onBack={() => setStep((current) => Math.max(0, current - 1))}
      onContinue={() => setStep((current) => current + 1)}
      onSubmit={() => void submit()}
      submitLabel={i18nT("Connect machine")}
      submitIcon={<IconPlugConnected className="h-4 w-4" />}
      submitTestId="connect-machine-submit"
    >
      {stepId === "machine" && (
        <div className="space-y-3 text-sm" data-testid="connect-machine-step-machine">
          <p>
            {i18nT(
              "Run Lodge models on a Linux computer with a GPU that your organization owns or rents. The machine asks Lodge for work over HTTPS, so it needs no inbound firewall rule.",
            )}
          </p>
          <label className="block space-y-1">
            <span>{i18nT("Machine name")}</span>
            <Input
              autoFocus
              value={machineName}
              placeholder={i18nT("For example Gym 5090")}
              onChange={(event) => setMachineName(event.target.value)}
              data-testid="connect-machine-name"
            />
            {runnerName ? (
              <span className={runnerTaken ? "text-xs text-destructive" : "text-xs text-muted-foreground"}>
                {runnerTaken
                  ? i18nT("A machine named {value0} is already connected.", { value0: runnerName })
                  : i18nT("Shown in Lodge as {value0}", { value0: runnerName })}
              </span>
            ) : null}
          </label>
        </div>
      )}
      {stepId === "group" && (
        <div className="space-y-3 text-sm" data-testid="connect-machine-step-group">
          <p>
            {i18nT(
              "People pick a GPU group when they run a model. Machines in the same group share its work. Lodge charges each run the hourly cost you set against your budget.",
            )}
          </p>
          {groups.length > 0 ? (
            <div className="flex gap-4">
              <label className="flex items-center gap-2">
                <input type="radio" checked={joinExisting} onChange={() => setJoinExisting(true)} />
                {i18nT("Add to an existing group")}
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="radio"
                  checked={!joinExisting}
                  onChange={() => setJoinExisting(false)}
                  data-testid="connect-machine-new-group"
                />
                {i18nT("Start a new group")}
              </label>
            </div>
          ) : null}
          {joinExisting ? (
            <label className="block space-y-1">
              <span>{i18nT("Group")}</span>
              <select
                className={selectClass}
                value={groupId}
                onChange={(event) => setGroupId(event.target.value)}
                aria-label={i18nT("Group")}
              >
                {groups.map((row) => (
                  <option key={row.id} value={row.id}>
                    {i18nT("{value0} · {value1} per hour", {
                      value0: row.display_name,
                      value1: formatMicroUsd(row.hourly_rate_microusd),
                    })}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <div className="space-y-3">
              <label className="block space-y-1">
                <span>{i18nT("Group name")}</span>
                <Input
                  value={groupName}
                  placeholder={i18nT("For example Gym GPUs")}
                  onChange={(event) => setGroupName(event.target.value)}
                  data-testid="connect-machine-group-name"
                />
                {labelTaken ? (
                  <span className="text-xs text-destructive">
                    {i18nT("A group with this name already exists. Add the machine to it instead.")}
                  </span>
                ) : null}
              </label>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 sm:items-end">
                <label className="block space-y-1">
                  <ConfigurationFieldLabel
                    label={i18nT("Cost per hour (USD)")}
                    help={i18nT("What an hour of this machine costs you. Lodge counts it against your budget; Lodge does not bill it.")}
                  />
                  <Input type="number" min={0.01} step={0.01} value={rate} onChange={(event) => setRate(Number(event.target.value))} />
                </label>
                <label className="block space-y-1">
                  <ConfigurationFieldLabel
                    label={i18nT("Longest run (hours)")}
                    help={i18nT("A run that goes longer is stopped. At most 168 hours.")}
                  />
                  <Input type="number" min={0.5} max={168} step={0.5} value={hours} onChange={(event) => setHours(Number(event.target.value))} />
                </label>
                <label className="block space-y-1">
                  <span>{i18nT("GPUs")}</span>
                  <Input type="number" min={0} max={8} step={1} value={gpus} onChange={(event) => setGpus(Number(event.target.value))} />
                </label>
              </div>
            </div>
          )}
        </div>
      )}
      {stepId === "budget" && (
        <div className="space-y-3 text-sm" data-testid="connect-machine-step-budget">
          <p>
            {i18nT(
              "Your organization has no model compute budget yet. Runs stop being accepted once this month's runs would exceed it.",
            )}
          </p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="block space-y-1">
              <span>{i18nT("Monthly budget (USD)")}</span>
              <Input type="number" min={1} value={monthly} onChange={(event) => setMonthly(Number(event.target.value))} />
            </label>
            <label className="block space-y-1">
              <span>{i18nT("Most one run may cost (USD)")}</span>
              <Input type="number" min={1} value={perRun} onChange={(event) => setPerRun(Number(event.target.value))} />
            </label>
          </div>
          {perRun > monthly ? (
            <p className="text-xs text-destructive">{i18nT("One run cannot cost more than the monthly budget.")}</p>
          ) : null}
        </div>
      )}
      {stepId === "review" && (
        <div className="space-y-3 text-sm" data-testid="connect-machine-step-review">
          <dl className="grid grid-cols-[10rem_minmax(0,1fr)] gap-x-3 gap-y-2">
            <dt className="text-muted-foreground">{i18nT("Machine")}</dt>
            <dd className="min-w-0 break-words">{runnerName}</dd>
            <dt className="text-muted-foreground">{i18nT("GPU group")}</dt>
            <dd className="min-w-0 break-words">
              {existingGroup
                ? existingGroup.display_name
                : i18nT("{value0} (new): {value1} per hour, runs up to {value2, plural, one {# hour} other {# hours}}, {value3, plural, one {# GPU} other {# GPUs}}", {
                    value0: groupName.trim(),
                    value1: formatMicroUsd(usd(rate)),
                    value2: hours,
                    value3: gpus,
                  })}
            </dd>
            <dt className="text-muted-foreground">{i18nT("Who can use it")}</dt>
            <dd>{i18nT("Every project, within its compute budget")}</dd>
            {needsBudget ? (
              <>
                <dt className="text-muted-foreground">{i18nT("Budget")}</dt>
                <dd>
                  {i18nT("{value0} a month, at most {value1} a run", {
                    value0: formatMicroUsd(usd(monthly)),
                    value1: formatMicroUsd(usd(perRun)),
                  })}
                </dd>
              </>
            ) : null}
          </dl>
          <p className="text-muted-foreground">
            {i18nT("Next, Lodge shows a token and one command to run on the machine.")}
          </p>
        </div>
      )}
    </ConfigurationWalkthrough>
  );
}
