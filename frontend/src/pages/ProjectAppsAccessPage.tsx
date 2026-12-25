import type {
  ReloadReview,
  WritebackReview,
} from "@/modules/app-workspace/writeback-review/types";
import { WritebackReviewButton } from "@/modules/app-workspace/writeback-review/WritebackReviewButton";
import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import {
  IconApps,
  IconLock,
  IconPencil,
  IconPlus,
  IconTrash,
} from "@tabler/icons-react";
import { toast } from "sonner";
import { extractErrorMessage } from "@/api/response";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { ConfigurationWalkthrough } from "@/components/workbench/ConfigurationWalkthrough";
import { useConfirm } from "@/providers/ConfirmProvider";
import { defineSourceText, useI18n, type LocalizedText } from "@/lib/i18n";
import {
  anonymousLabel,
  providerPreset,
  saveAccess,
  splitList,
} from "@/modules/app-workspace/publicAppAccess";
import { TEXTAREA } from "@/modules/app-workspace/PublicAppAccessSteps";
import { PublicAppAccessWalkthrough } from "@/modules/app-workspace/PublicAppAccessWalkthrough";
import { SourceProjectChoices } from "@/modules/app-workspace/PublicAppSources";
import { CopyableCode } from "@/modules/admin/adminUxControls";
import {
  externalAppAccessPath,
  externalAppTestPath,
  listExternalApps,
  registerExternalApp,
  revokeExternalApp,
  updateExternalApp,
  type ExternalApp,
  type ExternalAppList,
} from "@/modules/external-apps/api";

/**
 * Apps & API access: the frontends built on the Lodge SDKs that read this
 * project. Each has a public app id to put in the app's code, the web origins
 * allowed to call Lodge as it, and who may use it (by default, only users
 * signed in with the app's own accounts).
 */
export function ProjectAppsAccessPage() {
  const { t: i18nT } = useI18n();
  const { projectId } = useParams<{ projectId: string }>();
  const confirm = useConfirm();
  const [list, setList] = useState<ExternalAppList | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [registering, setRegistering] = useState(false);
  const [editing, setEditing] = useState<ExternalApp | null>(null);
  const [changingAccess, setChangingAccess] = useState<ExternalApp | null>(
    null,
  );

  const reload = useCallback(
    (signal?: AbortSignal) => {
      if (!projectId) return;
      listExternalApps(projectId, signal)
        .then((next) => {
          if (!signal?.aborted) setList(next);
        })
        .catch((failure: unknown) => {
          if (!signal?.aborted) {
            setLoadError(
              extractErrorMessage(
                failure,
                i18nT("The apps could not be loaded."),
              ),
            );
          }
        });
    },
    [i18nT, projectId],
  );

  useEffect(() => {
    const controller = new AbortController();
    reload(controller.signal);
    return () => controller.abort();
  }, [reload]);

  if (!projectId) return null;

  const reloadReview: ReloadReview = async () => {
    const next = await listExternalApps(projectId);
    setList(next);
    return next.writeback_review ?? null;
  };

  const revoke = async (app: ExternalApp) => {
    const confirmed = await confirm({
      title: defineSourceText("Revoke this app?"),
      description: defineSourceText(
        "Every request with its app id fails at once, for every user. Registering again issues a new app id.",
      ),
      confirmLabel: defineSourceText("Revoke app"),
      variant: "destructive",
    });
    if (!confirmed) return;
    try {
      await revokeExternalApp(projectId, app.id);
      reload();
    } catch (failure) {
      toast.error(
        extractErrorMessage(failure, i18nT("The app could not be revoked.")),
      );
    }
  };

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <header className="flex items-center justify-between gap-4 border-b border-border px-4 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <IconApps size={18} className="text-muted-foreground" />
          <h1 className="truncate text-sm font-semibold">
            {i18nT("Apps & API access")}
          </h1>
        </div>
        {list?.can_manage ? (
          <Button type="button" size="sm" onClick={() => setRegistering(true)}>
            <IconPlus />
            {i18nT("Register app")}
          </Button>
        ) : null}
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        {list?.can_manage && (
          <WritebackReviewButton
            review={list.writeback_review}
            projectId={projectId}
            reload={reloadReview}
          />
        )}
        {loadError ? (
          <p role="alert" className="text-sm text-destructive">
            {loadError}
          </p>
        ) : list === null ? (
          <div className="space-y-2" aria-busy="true">
            <Skeleton className="h-9 w-full" />
            <Skeleton className="h-9 w-full" />
          </div>
        ) : !list.can_manage ? (
          <p className="text-sm text-muted-foreground">
            {i18nT(
              "Registering apps needs app editing and data reading on this project, and the integration management capability of the workspace.",
            )}
          </p>
        ) : list.apps.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {i18nT(
              "No apps yet. Register the app you build with the Lodge SDK to get its app id, then sign its users in with your own accounts.",
            )}
          </p>
        ) : (
          <table className="w-full table-fixed text-xs">
            <thead className="text-left text-muted-foreground">
              <tr className="border-b border-border">
                <th className="w-1/5 py-1.5 pr-2 font-medium">
                  {i18nT("App")}
                </th>
                <th className="w-1/4 py-1.5 pr-2 font-medium">
                  {i18nT("App id")}
                </th>
                <th className="py-1.5 pr-2 font-medium">
                  {i18nT("Allowed origins")}
                </th>
                <th className="w-1/6 py-1.5 pr-2 font-medium">
                  {i18nT("Who can use it")}
                </th>
                <th className="w-24 py-1.5" aria-label={i18nT("Actions")} />
              </tr>
            </thead>
            <tbody>
              {list.apps.map((app) => (
                <AppRow
                  key={app.id}
                  app={app}
                  onEdit={() => setEditing(app)}
                  onAccess={() => setChangingAccess(app)}
                  onRevoke={() => void revoke(app)}
                />
              ))}
            </tbody>
          </table>
        )}
      </div>

      <RegisterWalkthrough
        review={list?.writeback_review}
        reloadReview={reloadReview}
        open={registering}
        onOpenChange={setRegistering}
        projectId={projectId}
        onRegistered={() => reload()}
      />
      {editing ? (
        <EditAppWalkthrough
          app={editing}
          projectId={projectId}
          onClose={() => setEditing(null)}
          onSaved={() => reload()}
        />
      ) : null}
      <PublicAppAccessWalkthrough
        open={changingAccess !== null}
        onOpenChange={(next) => {
          if (!next) setChangingAccess(null);
        }}
        title={i18nT("Who can use {value0}", {
          value0: changingAccess?.name ?? "",
        })}
        kind="external"
        initial={changingAccess?.access ?? null}
        testPath={externalAppTestPath(projectId, changingAccess?.id)}
        submitLabel={i18nT("Save")}
        onSubmit={async (update) => {
          if (!changingAccess) return;
          await saveAccess(
            externalAppAccessPath(projectId, changingAccess.id),
            update,
          );
          reload();
        }}
      />
    </div>
  );
}

function accessSummary(
  app: ExternalApp,
  translate: (text: LocalizedText) => string,
): string {
  if (app.access.mode !== "signed_in")
    return translate(anonymousLabel("external"));
  const preset = providerPreset(app.access.sign_in?.provider);
  return preset ? translate(preset.label) : translate("Signed-in users");
}

function AppRow({
  app,
  onEdit,
  onAccess,
  onRevoke,
}: {
  app: ExternalApp;
  onEdit: () => void;
  onAccess: () => void;
  onRevoke: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <tr className="border-b border-border align-top">
      <td className="break-words py-1.5 pr-2 font-medium">{app.name}</td>
      <td className="py-1.5 pr-2">
        <CopyableCode value={app.app_id} label={i18nT("app id")} />
      </td>
      <td className="py-1.5 pr-2">
        <ul className="max-h-24 space-y-0.5 overflow-y-auto">
          {app.allowed_origins.map((origin) => (
            <li
              key={origin}
              className="flex flex-wrap items-center gap-1 break-all"
            >
              {origin}
              {origin.startsWith("http://") ? (
                <Badge variant="outline">{i18nT("development")}</Badge>
              ) : null}
            </li>
          ))}
          {app.allowed_origins.length === 0 ? (
            <li className="text-muted-foreground">
              {i18nT("Server calls only")}
            </li>
          ) : null}
        </ul>
      </td>
      <td className="break-words py-1.5 pr-2">
        {app.access.mode === "signed_in" ? null : (
          <span className="text-amber-600 dark:text-amber-400">
            {i18nT("No sign-in")} ·{" "}
          </span>
        )}
        {accessSummary(app, i18nT)}
        {app.sources.length > 0 ? (
          <span className="mt-0.5 block text-muted-foreground">
            {i18nT(
              "Reads {value0} other projects, {value1} waiting for approval",
              {
                value0: app.sources.length,
                value1: app.sources.filter(
                  (source) => source.status === "pending",
                ).length,
              },
            )}
          </span>
        ) : null}
      </td>
      <td className="py-1.5">
        <span className="flex justify-end gap-0.5">
          <ShellTooltip label={defineSourceText("Rename or change origins")}>
            <Button
              type="button"
              variant="ghost"
              size="icon-xs"
              aria-label={i18nT("Rename or change origins")}
              onClick={onEdit}
            >
              <IconPencil />
            </Button>
          </ShellTooltip>
          <ShellTooltip label={defineSourceText("Change who can use it")}>
            <Button
              type="button"
              variant="ghost"
              size="icon-xs"
              aria-label={i18nT("Change who can use it")}
              onClick={onAccess}
            >
              <IconLock />
            </Button>
          </ShellTooltip>
          <ShellTooltip label={defineSourceText("Revoke app")}>
            <Button
              type="button"
              variant="ghost"
              size="icon-xs"
              aria-label={i18nT("Revoke app")}
              onClick={onRevoke}
            >
              <IconTrash />
            </Button>
          </ShellTooltip>
        </span>
      </td>
    </tr>
  );
}

function NameAndOrigins({
  name,
  origins,
  onName,
  onOrigins,
}: {
  name: string;
  origins: string;
  onName: (value: string) => void;
  onOrigins: (value: string) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="space-y-3 text-sm">
      <label className="block space-y-1 text-xs">
        <span className="block font-medium">{i18nT("App name")}</span>
        <Input value={name} onChange={(event) => onName(event.target.value)} />
      </label>
      <label className="block space-y-1 text-xs">
        <span className="block font-medium">
          {i18nT("Web origins your app runs on (one per line)")}
        </span>
        <textarea
          className={TEXTAREA}
          value={origins}
          placeholder={"https://your-app.example.com\nhttp://localhost:5173"}
          onChange={(event) => onOrigins(event.target.value)}
        />
        <span className="block text-muted-foreground">
          {i18nT(
            "Browsers may call Lodge as this app only from these exact origins. Use https; add an http://localhost origin only for development. Leave empty for an app that calls Lodge from its own server.",
          )}
        </span>
      </label>
    </div>
  );
}

function RegisterWalkthrough({
  review,
  reloadReview,
  open,
  onOpenChange,
  projectId,
  onRegistered,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: string;
  onRegistered: () => void;
  review?: WritebackReview | null;
  reloadReview: ReloadReview;
}) {
  const { t: i18nT } = useI18n();
  const [name, setName] = useState("");
  const [origins, setOrigins] = useState("");
  const [sources, setSources] = useState<string[]>([]);
  useEffect(() => {
    if (open) {
      setName("");
      setOrigins("");
      setSources([]);
    }
  }, [open]);
  return (
    <PublicAppAccessWalkthrough
      open={open}
      onOpenChange={onOpenChange}
      title={i18nT("Register an app")}
      kind="external"
      initial={null}
      testPath={externalAppTestPath(projectId)}
      leadingSteps={[
        {
          label: i18nT("Name and origins"),
          render: () => (
            <NameAndOrigins
              name={name}
              origins={origins}
              onName={setName}
              onOrigins={setOrigins}
            />
          ),
          problem: () =>
            name.trim() ? null : defineSourceText("Name the app."),
        },
      ]}
      trailingSteps={[
        {
          label: i18nT("Source projects"),
          render: () => (
            <SourceProjectChoices
              appProjectId={projectId}
              selected={sources}
              onChange={setSources}
              declared={[]}
            />
          ),
        },
      ]}
      review={
        <div className="text-xs text-muted-foreground">
          <WritebackReviewButton
            review={review}
            projectId={projectId}
            reload={reloadReview}
          />
          {i18nT("Lodge issues the app's public app id when you register it.")}
        </div>
      }
      submitLabel={i18nT("Register")}
      onSubmit={async (access) => {
        await registerExternalApp(projectId, {
          name: name.trim(),
          allowed_origins: splitList(origins),
          access,
          source_project_ids: sources,
        });
        onRegistered();
      }}
    />
  );
}

function EditAppWalkthrough({
  app,
  projectId,
  onClose,
  onSaved,
}: {
  app: ExternalApp;
  projectId: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [name, setName] = useState(app.name);
  const [origins, setOrigins] = useState(app.allowed_origins.join("\n"));
  const savedSources = app.sources.map((source) => source.project_id);
  const [sources, setSources] = useState(savedSources);
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      await updateExternalApp(projectId, app.id, {
        name: name.trim(),
        allowed_origins: splitList(origins),
        ...(sources.length === savedSources.length &&
        sources.every((id) => savedSources.includes(id))
          ? {}
          : { source_project_ids: sources }),
      });
      onSaved();
      onClose();
    } catch (failure) {
      setError(
        extractErrorMessage(failure, i18nT("The app could not be saved.")),
      );
    } finally {
      setBusy(false);
    }
  };
  return (
    <ConfigurationWalkthrough
      open
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
      title={i18nT("Edit {value0}", { value0: app.name })}
      steps={[i18nT("Name and origins"), i18nT("Review")]}
      step={step}
      error={error}
      busy={busy}
      onBack={() => setStep(0)}
      onContinue={() => {
        if (!name.trim()) {
          setError(i18nT("Name the app."));
          return;
        }
        setError(null);
        setStep(1);
      }}
      onSubmit={() => void save()}
      submitLabel={i18nT("Save")}
    >
      {step === 0 ? (
        <div className="space-y-4">
          <NameAndOrigins
            name={name}
            origins={origins}
            onName={setName}
            onOrigins={setOrigins}
          />
          <div className="space-y-1 border-t border-border pt-3">
            <h3 className="text-sm font-medium">{i18nT("Source projects")}</h3>
            <SourceProjectChoices
              appProjectId={projectId}
              selected={sources}
              onChange={setSources}
              declared={app.sources}
              disabled={busy}
            />
          </div>
        </div>
      ) : (
        <dl className="grid grid-cols-[minmax(0,10rem)_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
          <dt className="text-muted-foreground">{i18nT("App name")}</dt>
          <dd className="break-words">{name.trim()}</dd>
          <dt className="text-muted-foreground">{i18nT("Allowed origins")}</dt>
          <dd className="break-all">
            {splitList(origins).join(", ") || i18nT("Server calls only")}
          </dd>
          <dt className="text-muted-foreground">{i18nT("Source projects")}</dt>
          <dd>{sources.length}</dd>
        </dl>
      )}
    </ConfigurationWalkthrough>
  );
}
