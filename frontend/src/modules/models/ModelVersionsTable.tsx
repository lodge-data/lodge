import { useState } from "react";
import { toast } from "sonner";

import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";
import {
  approveModelVersion,
  releaseModelVersion,
  type ModelRelease,
  type ModelRun,
  type ModelVersion,
} from "./api";

interface Props {
  modelId: string;
  versions: ModelVersion[];
  runs: ModelRun[];
  releases: ModelRelease[];
  onVersionChanged: (version: ModelVersion) => void;
  onReleaseCreated: (release: ModelRelease) => void;
}

const DEFAULT_RELEASE_CHANNEL = "production";

export function ModelVersionsTable({
  modelId,
  versions,
  runs,
  releases,
  onVersionChanged,
  onReleaseCreated,
}: Props) {
  const { t: i18nT } = useI18n();
  const [releaseVersion, setReleaseVersion] = useState<ModelVersion | null>(
    null,
  );
  const [releaseChannel, setReleaseChannel] = useState(DEFAULT_RELEASE_CHANNEL);
  const [releaseStep, setReleaseStep] = useState(0);
  const [releasing, setReleasing] = useState(false);
  const successfulEvaluations = runs.filter(
    (run) => run.run_kind === "evaluate" && run.status === "succeeded",
  );

  async function approve(version: ModelVersion) {
    const evaluation = successfulEvaluations.find(
      (run) => run.source_model_version_id === version.id,
    );
    if (!evaluation) return;
    try {
      onVersionChanged(
        await approveModelVersion(modelId, version.id, evaluation.id),
      );
      toast.success(i18nT("Model version approved"));
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Approval failed"),
      );
    }
  }

  function openRelease(version: ModelVersion) {
    setReleaseVersion(version);
    setReleaseChannel(DEFAULT_RELEASE_CHANNEL);
    setReleaseStep(0);
  }

  async function release() {
    if (!releaseVersion) return;
    const channel = releaseChannel.trim();
    if (!channel) return;
    setReleasing(true);
    try {
      onReleaseCreated(
        await releaseModelVersion(modelId, releaseVersion.id, channel),
      );
      toast.success(i18nT("Release channel updated"));
      setReleaseVersion(null);
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Release failed"),
      );
    } finally {
      setReleasing(false);
    }
  }

  if (versions.length === 0) {
    return (
      <div className="border border-dashed p-6 text-center text-xs text-muted-foreground">
        {i18nT(
          "A successful training run creates the first immutable version.",
        )}
      </div>
    );
  }

  return (
    <div className="max-h-[300px] overflow-auto border">
      <table
        className="w-full table-fixed text-left text-xs"
        data-testid="model-versions-table"
      >
        <thead className="sticky top-0 z-10 bg-background text-muted-foreground">
          <tr className="border-b">
            <th className="w-[12%] px-2 py-1.5 font-medium">
              {i18nT("Version")}
            </th>
            <th className="w-[17%] px-2 py-1.5 font-medium">
              {i18nT("State")}
            </th>
            <th className="w-[25%] px-2 py-1.5 font-medium">
              {i18nT("Evidence")}
            </th>
            <th className="w-[20%] px-2 py-1.5 font-medium">
              {i18nT("Channel")}
            </th>
            <th className="w-[26%] px-2 py-1.5 font-medium">
              {i18nT("Actions")}
            </th>
          </tr>
        </thead>
        <tbody>
          {versions.map((version) => {
            const evaluation = successfulEvaluations.find(
              (run) => run.source_model_version_id === version.id,
            );
            const activeChannels = releases
              .filter(
                (release) =>
                  release.model_version_id === version.id &&
                  release.superseded_at === null,
              )
              .map((release) => release.channel);
            return (
              <tr key={version.id} className="border-b align-top">
                <td className="px-2 py-2 font-medium">
                  {i18nT("Version {value0}", { value0: version.version })}
                </td>
                <td className="px-2 py-2 capitalize">{version.state}</td>
                <td className="px-2 py-2">
                  <span className="block font-mono text-caption">
                    {version.artifact_sha256.slice(0, 12)}
                  </span>
                  {version.training_summary.algorithm ? (
                    <span
                      className="block font-mono text-caption"
                      data-testid="model-version-algorithm"
                    >
                      {version.training_summary.algorithm}
                      {version.training_summary.requested_algorithm &&
                      version.training_summary.requested_algorithm !==
                        version.training_summary.algorithm
                        ? ` (${version.training_summary.requested_algorithm})`
                        : ""}
                    </span>
                  ) : null}
                  <span className="block text-caption text-muted-foreground">
                    {Object.entries(version.metrics_summary)
                      .slice(0, 3)
                      .map(([key, value]) => `${key} ${String(value)}`)
                      .join(" · ") || i18nT("No summary metrics")}
                  </span>
                </td>
                <td className="px-2 py-2">
                  {activeChannels.length ? activeChannels.join(", ") : "—"}
                </td>
                <td className="px-2 py-2">
                  {version.state === "candidate" ? (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={!evaluation}
                      onClick={() => void approve(version)}
                    >
                      {evaluation ? i18nT("Approve") : i18nT("Evaluate first")}
                    </Button>
                  ) : null}
                  {version.state === "approved" &&
                  version.source_kind === "managed_import" ? (
                    <span className="text-muted-foreground">
                      {i18nT("Managed by Lodge")}
                    </span>
                  ) : null}
                  {version.state === "approved" &&
                  version.source_kind !== "managed_import" ? (
                    <div className="flex items-center">
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => openRelease(version)}
                      >
                        {i18nT("Release…")}
                      </Button>
                    </div>
                  ) : null}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <ConfigurationWalkthrough
        open={releaseVersion !== null}
        onOpenChange={(open) => !open && setReleaseVersion(null)}
        title={i18nT("Release model version")}
        steps={[i18nT("Choose a channel"), i18nT("Review release")]}
        step={releaseStep}
        busy={releasing}
        canContinue={Boolean(releaseChannel.trim())}
        onBack={() => setReleaseStep(0)}
        onContinue={() => setReleaseStep(1)}
        onSubmit={() => void release()}
        submitLabel={i18nT("Release version")}
      >
        {releaseStep === 0 ? (
          <div className="grid gap-4">
            <div>
              <h3 className="text-base font-semibold">
                {i18nT("Where should this version be available?")}
              </h3>
              <p className="mt-1 text-sm text-muted-foreground">
                {i18nT(
                  "Releasing to an existing channel replaces its current version while preserving its history.",
                )}
              </p>
            </div>
            <label className="grid gap-1 text-xs font-medium">
              {i18nT("Channel")}
              <Input
                autoFocus
                value={releaseChannel}
                pattern="[a-z0-9][a-z0-9_-]*"
                onChange={(event) => setReleaseChannel(event.target.value)}
              />
            </label>
          </div>
        ) : (
          <div className="grid gap-4">
            <div>
              <h3 className="text-base font-semibold">
                {i18nT("Review the release")}
              </h3>
              <p className="mt-1 text-sm text-muted-foreground">
                {i18nT(
                  "Confirm the immutable version and destination channel.",
                )}
              </p>
            </div>
            <dl className="grid grid-cols-[8rem_minmax(0,1fr)] border text-sm">
              <dt className="border-b px-3 py-2 text-muted-foreground">
                {i18nT("Version")}
              </dt>
              <dd className="border-b px-3 py-2 font-medium">
                {releaseVersion?.version}
              </dd>
              <dt className="px-3 py-2 text-muted-foreground">
                {i18nT("Channel")}
              </dt>
              <dd className="px-3 py-2 font-medium">{releaseChannel}</dd>
            </dl>
          </div>
        )}
      </ConfigurationWalkthrough>
    </div>
  );
}
