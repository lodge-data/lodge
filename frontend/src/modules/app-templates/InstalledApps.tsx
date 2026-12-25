/**
 * Apps installed from templates, and the signal that a template has a newer
 * version: a list on the App store page and a button in the app's own
 * toolbar. Either opens the update walkthrough.
 */

import { lazy, Suspense, useState } from "react";
import { IconRefreshDot } from "@tabler/icons-react";

import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { GroupLabel } from "@/components/ui/group-label";
import { defineSourceText, useI18n } from "@/lib/i18n";

import type { AppTemplateInstallSummary } from "./api";
import { LoadFailure } from "./LoadFailure";
import { ROW_LIST } from "./MissingList";
import { useAppTemplateInstalls } from "./useAppTemplateCatalog";

// The walkthrough loads only when someone starts an update.
const UpdateAppTemplateDialog = lazy(() =>
  import("./UpdateAppTemplateDialog").then((module) => ({
    default: module.UpdateAppTemplateDialog,
  })),
);

function UpdateWalkthrough({
  projectId,
  install,
  onClose,
  onUpdated,
}: {
  projectId: string;
  install: AppTemplateInstallSummary | null;
  onClose: () => void;
  onUpdated: () => void;
}) {
  return install ? (
    <Suspense fallback={null}>
      <UpdateAppTemplateDialog
        key={install.id}
        projectId={projectId}
        install={install}
        onClose={onClose}
        onUpdated={onUpdated}
      />
    </Suspense>
  ) : null;
}

function InstallStatus({ install }: { install: AppTemplateInstallSummary }) {
  const { t: i18nT } = useI18n();
  if (install.template_status === "deleted") {
    return <Badge variant="secondary">{i18nT("Template deleted")}</Badge>;
  }
  if (install.template_status === "unpublished") {
    return <Badge variant="secondary">{i18nT("No longer published")}</Badge>;
  }
  if (!install.update_available) {
    return <Badge variant="outline">{i18nT("Up to date")}</Badge>;
  }
  return null;
}

/** The App store's list of this project's installed apps, with updates. */
export function InstalledAppsSection({ projectId }: { projectId: string }) {
  const { installs, error, reload } = useAppTemplateInstalls(projectId);
  // The walkthrough keeps the install it opened with and stays mounted while
  // the list reloads after an update, so its report stays open.
  const [updating, setUpdating] = useState<AppTemplateInstallSummary | null>(
    null,
  );
  return (
    <>
      <InstallList
        installs={installs}
        error={error}
        onRetry={reload}
        onUpdate={setUpdating}
      />
      <UpdateWalkthrough
        projectId={projectId}
        install={updating}
        onClose={() => setUpdating(null)}
        onUpdated={reload}
      />
    </>
  );
}

function InstallList({
  installs,
  error,
  onRetry,
  onUpdate,
}: {
  installs: AppTemplateInstallSummary[] | null;
  error: string | null;
  onRetry: () => void;
  onUpdate: (install: AppTemplateInstallSummary) => void;
}) {
  const { t: i18nT } = useI18n();
  if (error !== null && installs === null) {
    return (
      <div className="shrink-0 pb-3">
        <LoadFailure
          message={i18nT("Your installed apps could not be loaded: {value0}", {
            value0: error,
          })}
          onRetry={onRetry}
        />
      </div>
    );
  }
  if (!installs || installs.length === 0) return null;
  return (
    <section
      className="flex shrink-0 flex-col gap-1.5 pb-3"
      data-testid="installed-apps"
    >
      <GroupLabel className="px-0">
        {i18nT("Installed in this project")}
      </GroupLabel>
      <ul className={ROW_LIST}>
        {installs.map((install) => (
          <li
            key={install.id}
            className="flex min-w-0 items-center justify-between gap-3 px-3 py-1.5"
            data-testid={`installed-app-${install.app_workspace_id}`}
          >
            <div className="min-w-0">
              <div className="truncate text-body font-medium">
                {install.app_name}
              </div>
              <div className="truncate text-label text-muted-foreground">
                {install.template_name
                  ? i18nT("From {value0}, version {value1}", {
                      value0: install.template_name,
                      value1: install.version ?? "",
                    })
                  : i18nT("From a deleted template")}
              </div>
            </div>
            {install.update_available ? (
              <Button
                size="xs"
                onClick={() => onUpdate(install)}
                data-testid={`update-app-${install.app_workspace_id}`}
              >
                {i18nT("Update to version {value0}", {
                  value0: install.latest_version ?? "",
                })}
              </Button>
            ) : (
              <InstallStatus install={install} />
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The app toolbar's update button, shown only when its template has a
 *  newer version. ``onUpdated`` reloads the app's saved source. */
export function AppTemplateUpdateControl({
  projectId,
  workspaceId,
  onUpdated,
}: {
  projectId: string;
  workspaceId: string;
  onUpdated: () => void;
}) {
  const { t: i18nT } = useI18n();
  const { installs, reload } = useAppTemplateInstalls(projectId, workspaceId);
  // The walkthrough keeps the install it opened with: once the update
  // commits, the list no longer offers it, but the report stays open.
  const [updating, setUpdating] = useState<AppTemplateInstallSummary | null>(
    null,
  );
  const install = installs?.find(
    (item) => item.app_workspace_id === workspaceId && item.update_available,
  );
  if (!install && !updating) return null;
  return (
    <>
      {install ? (
        <ShellTooltip
          label={defineSourceText("Version {value0} of {value1} is available", {
            value0: install.latest_version ?? "",
            value1: install.template_name ?? "",
          })}
        >
          <Button
            type="button"
            variant="outline"
            size="xs"
            onClick={() => setUpdating(install)}
            data-testid="app-template-update-available"
          >
            <IconRefreshDot />
            {i18nT("Update available")}
          </Button>
        </ShellTooltip>
      ) : null}
      <UpdateWalkthrough
        projectId={projectId}
        install={updating}
        onClose={() => setUpdating(null)}
        onUpdated={() => {
          reload();
          onUpdated();
        }}
      />
    </>
  );
}
