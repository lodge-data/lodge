import { IconPlayerPlay, IconSquare } from "@tabler/icons-react";
import { useState, type FormEvent } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import {
  createModelDeployment,
  stopModelDeployment,
  type ModelAsset,
  type ModelDeployment,
  type ModelRelease,
  type ModelServingCapacity,
} from "./api";
import {
  deploymentCost,
  deploymentHardware,
  deploymentPresentationMessages,
  requestCostCeiling,
} from "./deploymentPresentation";
import { formatMicroUsd } from "./format";
import { ModelStartupNotice } from "./ModelStartupNotice";
import { ModelDeploymentStatus } from "./ModelDeploymentStatus";
import { ModelInferenceTester } from "./ModelInferenceTester";

const activeStatuses = new Set(["queued", "provisioning", "ready", "stopping"]);
const fieldClass =
  "h-8 rounded border border-input bg-background px-2 text-xs focus:outline-none focus:ring-2 focus:ring-ring";

interface Props {
  model: ModelAsset;
  capacity: ModelServingCapacity;
  deployments: ModelDeployment[];
  releases: ModelRelease[];
  onChanged: (deployment: ModelDeployment) => void;
  preferredProfileId?: string | null;
  compatibleProfileIds?: string[];
}

export function ModelServingWorkbench({
  model,
  capacity,
  deployments,
  releases,
  onChanged,
  preferredProfileId,
  compatibleProfileIds,
}: Props) {
  const { t: i18nT } = useI18n();
  const presentationMessages = deploymentPresentationMessages(i18nT);
  const eligibleProfiles = compatibleProfileIds
    ? capacity.profiles.filter((profile) =>
        compatibleProfileIds.includes(profile.id),
      )
    : capacity.profiles;
  const hasPreferredProfile = eligibleProfiles.some(
    (profile) => profile.id === preferredProfileId,
  );
  const initialProfileId = hasPreferredProfile
    ? (preferredProfileId ?? "")
    : (eligibleProfiles[0]?.id ?? "");
  const [profileId, setProfileId] = useState(initialProfileId);
  const [profileOverridden, setProfileOverridden] =
    useState(!hasPreferredProfile);
  const [channel, setChannel] = useState("production");
  const [deploying, setDeploying] = useState(false);
  const selectedProfile = eligibleProfiles.find(
    (profile) => profile.id === profileId,
  );
  const releaseExists = releases.some(
    (release) => release.channel === channel && release.superseded_at === null,
  );
  const deploymentQuotaFull =
    capacity.active_deployments >= capacity.max_active_deployments;

  async function deploy(event: FormEvent) {
    event.preventDefault();
    if (!profileId || !releaseExists || deploymentQuotaFull) return;
    setDeploying(true);
    try {
      const deployment = await createModelDeployment(model.id, {
        channel,
        serving_profile_id: profileOverridden ? profileId : undefined,
      });
      onChanged(deployment);
      toast.success(i18nT("Model deployment queued"));
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : i18nT("Failed to deploy model"),
      );
    } finally {
      setDeploying(false);
    }
  }

  async function stop(deployment: ModelDeployment) {
    try {
      onChanged(await stopModelDeployment(deployment.id));
      toast.success(i18nT("Deployment stop requested"));
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : i18nT("Failed to stop deployment"),
      );
    }
  }

  return (
    <section className="border" data-testid="model-serving-workbench">
      <div className="flex min-h-9 flex-wrap items-center gap-2 border-b bg-muted/20 px-2 py-1">
        <strong className="mr-auto text-xs">
          {i18nT("Live serving")}
        </strong>
        <form
          className="flex min-w-0 flex-wrap items-center gap-1"
          onSubmit={deploy}
        >
          <Input
            className="h-7 w-28 text-xs"
            aria-label={i18nT("Release channel")}
            value={channel}
            pattern="[a-z0-9][a-z0-9_-]*"
            onChange={(event) => setChannel(event.target.value)}
          />
          <select
            className={`${fieldClass} h-7 max-w-64`}
            aria-label={i18nT("Serving profile")}
            value={profileId}
            onChange={(event) => {
              setProfileId(event.target.value);
              setProfileOverridden(event.target.value !== preferredProfileId);
            }}
          >
            {eligibleProfiles.map((profile) => (
              <option key={profile.id} value={profile.id}>
                {profile.display_name} · {profile.region} · 0–
                {profile.max_replicas}
              </option>
            ))}
          </select>
          <Button
            size="sm"
            className="h-7"
            disabled={
              deploying || !profileId || !releaseExists || deploymentQuotaFull
            }
          >
            <IconPlayerPlay className="h-3.5 w-3.5" />
            {deploying ? i18nT("Queueing…") : i18nT("Deploy")}
          </Button>
        </form>
      </div>
      <div className="grid grid-cols-4 border-b text-caption">
        <div className="border-r px-2 py-1.5">
          <span className="block text-muted-foreground">
            {i18nT("Serving budget")}
          </span>
          <strong>
            {formatMicroUsd(capacity.monthly_remaining_microusd)}{" "}
            {i18nT("remaining")}
          </strong>
        </div>
        <div className="border-r px-2 py-1.5">
          <span className="block text-muted-foreground">
            {i18nT("Deployments")}
          </span>
          <strong>
            {capacity.active_deployments} / {capacity.max_active_deployments}
          </strong>
        </div>
        <div className="border-r px-2 py-1.5">
          <span className="block text-muted-foreground">
            {i18nT("Requests")}
          </span>
          <strong>
            {capacity.requests_last_minute} / {capacity.max_requests_per_minute}{" "}
            {i18nT("per min")}
          </strong>
        </div>
        <div className="px-2 py-1.5">
          <span className="block text-muted-foreground">
            {i18nT("Request ceiling")}
          </span>
          <strong>
            {requestCostCeiling(selectedProfile, presentationMessages)}
          </strong>
        </div>
      </div>
      {selectedProfile?.runtime_kind === "lodge_m3_resolver" &&
      !deployments.some(
        (deployment) =>
          deployment.status === "ready" &&
          deployment.serving_profile_id === selectedProfile.id,
      ) ? (
        <div className="border-b px-2 py-2">
          <ModelStartupNotice m3 />
        </div>
      ) : null}
      {!releaseExists ? (
        <p className="border-b px-2 py-1.5 text-xs text-destructive">
          {i18nT(
            "Release this model to the selected channel before deploying it.",
          )}
        </p>
      ) : null}
      <div className="max-h-56 overflow-auto border-b">
        <table className="w-full table-fixed text-left text-xs">
          <thead className="sticky top-0 bg-background text-muted-foreground">
            <tr className="border-b">
              <th className="w-[18%] px-2 py-1 font-medium">
                {i18nT("Channel")}
              </th>
              <th className="w-[20%] px-2 py-1 font-medium">
                {i18nT("State")}
              </th>
              <th className="w-[22%] px-2 py-1 font-medium">
                {i18nT("Scale")}
              </th>
              <th className="w-[28%] px-2 py-1 font-medium">{i18nT("Cost")}</th>
              <th className="w-[12%] px-2 py-1 font-medium" />
            </tr>
          </thead>
          <tbody>
            {deployments.map((deployment) => {
              const cost = deploymentCost(deployment, presentationMessages);
              const hardware = deploymentHardware(
                deployment,
                capacity.profiles,
                presentationMessages,
              );
              return (
                <tr key={deployment.id} className="border-b align-top">
                  <td className="px-2 py-1.5">
                    <span className="block font-medium">
                      {deployment.channel}
                    </span>
                    <span className="font-mono text-caption text-muted-foreground">
                      {deployment.id.slice(0, 8)}
                    </span>
                  </td>
                  <td className="px-2 py-1.5">
                    <ModelDeploymentStatus deployment={deployment} />
                  </td>
                  <td className="px-2 py-1.5">
                    <span className="block">
                      0–{deployment.max_replicas} · {deployment.region}
                    </span>
                    <span className="text-caption text-muted-foreground">
                      {i18nT("Scales to zero when idle")} · {hardware.primary}
                    </span>
                    <span className="block text-caption text-muted-foreground">
                      {hardware.secondary}
                    </span>
                  </td>
                  <td className="px-2 py-1.5">
                    <span className="block">{cost.primary}</span>
                    <span className="text-caption text-muted-foreground">
                      {cost.secondary}
                    </span>
                  </td>
                  <td className="px-2 py-1 text-right">
                    {activeStatuses.has(deployment.status) ? (
                      <CompactIconButton
                        label={i18nT("Stop deployment")}
                        onClick={() => void stop(deployment)}
                      >
                        <IconSquare className="h-3.5 w-3.5" />
                      </CompactIconButton>
                    ) : null}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {deployments.length === 0 ? (
          <p className="p-5 text-center text-xs text-muted-foreground">
            {i18nT("No live deployments yet.")}
          </p>
        ) : null}
      </div>

      <ModelInferenceTester
        key={model.id}
        model={model}
        deployments={deployments}
        profiles={capacity.profiles}
      />
    </section>
  );
}
