import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { IconArrowRight, IconSend } from "@tabler/icons-react";

import { apiFetch } from "@/api/client";
import { PillButton } from "@/components/ui/details-panel";
import { GroupLabel } from "@/components/ui/group-label";
import { IconAction } from "@/components/ui/icon-action";
import { NavItem } from "@/components/ui/nav-item";
import { Pill } from "@/components/ui/pill";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveProject } from "@/hooks/useActiveProject";
import { useProjectActiveWork } from "@/hooks/useProjectActiveWork";
import { formatRelativeAge } from "@/lib/format";
import { formatVerb } from "@/modules/activity/verbs";
import type { AssetDescriptor } from "@/modules/workspace/api";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import { assetOpenPath, useOpenAsset } from "@/modules/workspace/useOpenAsset";
import { useI18n } from "@/lib/i18n";
import { HomeSetupGate } from "@/modules/setup/HomeSetupGate";
import { ProjectHomeEmptyApps } from "./ProjectHomeEmptyApps";
import { useProjectHomeAssets } from "./useProjectHomeAssets";
import { ActiveWorkSection } from "@/modules/activity/ActiveWorkSection";
import { HiddenRecordsCard } from "@/modules/admin/dataAccess/HiddenRecordsCard";
import { UnapprovedChangesCard } from "@/modules/viewAs/UnapprovedChangesCard";
import { handedPrompt } from "@/modules/research-agent/handedPrompt";

/** The link target before the click-time resume lookup answers. */
function seededChatPath(asset: AssetDescriptor, projectId: string): string {
  return assetOpenPath(asset.kind, projectId, asset.id);
}

interface HomeActivityEntry {
  id: string;
  at: string;
  actor: string | null;
  text: string;
  kind: string;
  verb?: string | null;
  payload?: Record<string, unknown> | null;
}

interface ConversationRow {
  id: string;
  title: string | null;
  updated_at: string;
  last_message_at?: string | null;
}

function Screenshot({
  asset,
  className,
  size = "lg",
}: {
  asset: AssetDescriptor;
  className: string;
  /** ``sm`` thumbs have no room for words: icon only, clipped. */
  size?: "sm" | "lg";
}) {
  const { t: i18nT } = useI18n();
  const [failed, setFailed] = useState(false);
  if (!asset.screenshot_url || failed) {
    const meta = getAssetKindMeta(asset.kind);
    return (
      <div
        className={`flex items-center justify-center overflow-hidden bg-background ${className}`}
      >
        <div className="flex flex-col items-center gap-1.5 text-muted-foreground/60">
          <meta.Icon
            className={size === "sm" ? "size-4" : "size-6"}
            aria-hidden
          />
          {size === "lg" ? (
            <span className="text-caption">{i18nT("No snapshot yet")}</span>
          ) : null}
        </div>
      </div>
    );
  }
  return (
    <img
      src={asset.screenshot_url}
      alt=""
      loading="lazy"
      onError={() => setFailed(true)}
      className={`bg-background object-cover object-top ${className}`}
    />
  );
}

function SectionLabel({ children }: { children: React.ReactNode }) {
  return <GroupLabel className="px-0">{children}</GroupLabel>;
}

/** Card surface shared by the resume card, app cards and workspace tiles. */
const TILE =
  "rounded-xl bg-surface-raised transition-colors duration-150 hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

export function ProjectHomePage() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { projectId: routeProjectId } = useParams<{ projectId: string }>();
  const { activeProjectId, activeProject } = useActiveProject();
  const projectId = routeProjectId ?? activeProjectId;
  const navigate = useNavigate();
  const activeWork = useProjectActiveWork(projectId);

  const {
    assets,
    failed: assetsFailed,
    retry: retryAssets,
  } = useProjectHomeAssets(projectId);
  const [activity, setActivity] = useState<HomeActivityEntry[] | null>(null);
  const [conversations, setConversations] = useState<ConversationRow[] | null>(
    null,
  );
  const [ask, setAsk] = useState("");
  const [asking, setAsking] = useState(false);
  const [askError, setAskError] = useState(false);

  useEffect(() => {
    if (!projectId) return;
    const controller = new AbortController();
    // Ignore updates after unmount or a project switch.
    const live = () => !controller.signal.aborted;
    apiFetch<{ entries: HomeActivityEntry[] }>(
      `/projects/${projectId}/activity/home?limit=14`,
      { signal: controller.signal },
    )
      .then((page) => live() && setActivity(page.entries))
      .catch(() => live() && setActivity([]));
    apiFetch<ConversationRow[]>(
      `/research/conversations?project_id=${projectId}`,
      { signal: controller.signal },
    )
      .then((rows) => live() && setConversations(rows.slice(0, 5)))
      .catch(() => live() && setConversations([]));
    return () => controller.abort();
  }, [projectId]);

  const apps = useMemo(
    () => (assets ?? []).filter((asset) => asset.kind === "app_workspace"),
    [assets],
  );
  const workspaces = useMemo(
    () =>
      (assets ?? [])
        .filter((asset) => asset.kind !== "app_workspace")
        .slice(0, 6),
    [assets],
  );
  // The one thing you touched last, apps included: the resume target.
  const resume = (assets ?? [])[0] ?? null;

  // Opening a workspace resumes its most recent chat (useOpenAsset).
  const { openAsset: openOpenable } = useOpenAsset();
  const openAsset = useCallback(
    async (asset: AssetDescriptor) => {
      if (!projectId) return;
      await openOpenable({
        kind: asset.kind,
        id: asset.id,
        project_id: projectId,
      });
    },
    [openOpenable, projectId],
  );

  const submitAsk = useCallback(async () => {
    const question = ask.trim();
    if (!projectId || !question || asking) return;
    setAsking(true);
    setAskError(false);
    try {
      const conversation = await apiFetch<{ id: string }>(
        "/research/conversations",
        {
          method: "POST",
          body: JSON.stringify({ project_id: projectId, title: null }),
        },
      );
      navigate(
        `/projects/${projectId}/research?conversation=${conversation.id}&q=${encodeURIComponent(question)}`,
        { state: handedPrompt(question) },
      );
    } catch {
      setAsking(false);
      setAskError(true);
    }
  }, [ask, asking, navigate, projectId]);

  if (!projectId) return null;

  return (
    <div className="mx-auto flex h-full w-full max-w-6xl flex-col px-6 pt-6">
      <div className="flex min-h-0 flex-1 gap-8 overflow-y-auto pb-6">
        <div className="flex min-w-0 flex-1 flex-col gap-8">
          <HomeSetupGate projectId={projectId} assets={assets} />
          <HiddenRecordsCard projectId={projectId} mode="link" />
          <UnapprovedChangesCard projectId={projectId} />
          {resume ? (
            <section className="flex flex-col gap-2">
              <SectionLabel>{i18nT("Continue")}</SectionLabel>
              <Link
                to={seededChatPath(resume, projectId)}
                onClick={(event) => {
                  if (event.metaKey || event.ctrlKey || event.shiftKey) return;
                  event.preventDefault();
                  void openAsset(resume);
                }}
                className={`group flex items-center gap-4 px-3 py-2.5 ${TILE}`}
              >
                <Screenshot
                  asset={resume}
                  size="sm"
                  className="h-14 w-28 shrink-0 rounded-lg"
                />
                <div className="min-w-0">
                  <div className="truncate text-body font-medium">
                    {resume.name}
                  </div>
                  <div className="text-label text-muted-foreground">
                    {i18nT("{value0} · edited {value1} {value2}", {
                      value0: i18nT(getAssetKindMeta(resume.kind).displayName),
                      value1: " ",
                      value2: formatRelativeAge(resume.updated_at),
                    })}
                  </div>
                </div>
                <span className="ml-auto flex shrink-0 items-center gap-1 text-label font-medium text-primary">
                  {i18nRich("Resume")}
                  <IconArrowRight
                    className="size-3.5 transition-transform group-hover:translate-x-0.5"
                    aria-hidden
                  />
                </span>
              </Link>
            </section>
          ) : null}

          {activeWork ? (
            <ActiveWorkSection projectId={projectId} items={activeWork} />
          ) : null}

          {assetsFailed ? (
            <div
              className="flex items-center justify-between gap-3 rounded-xl border border-destructive/30 bg-destructive/5 px-4 py-2.5 text-body"
              role="alert"
            >
              <span>{i18nT("Could not load apps and workspaces.")}</span>
              <PillButton onClick={retryAssets}>{i18nT("Retry")}</PillButton>
            </div>
          ) : null}

          <section className="flex flex-col gap-2">
            <SectionLabel>{i18nT("Apps")}</SectionLabel>
            {assetsFailed ? null : assets === null ? (
              <div
                className="grid grid-cols-1 gap-4 sm:grid-cols-2"
                role="status"
                aria-label={i18nT("Loading apps")}
              >
                {[0, 1].map((index) => (
                  <Skeleton
                    key={index}
                    className="h-56 rounded-xl bg-muted/70"
                  />
                ))}
              </div>
            ) : apps.length === 0 ? (
              <ProjectHomeEmptyApps />
            ) : (
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                {apps.map((app) => (
                  <Link
                    key={app.id}
                    to={seededChatPath(app, projectId)}
                    onClick={(event) => {
                      if (event.metaKey || event.ctrlKey || event.shiftKey)
                        return;
                      event.preventDefault();
                      void openAsset(app);
                    }}
                    className={`group flex flex-col p-2 ${TILE}`}
                  >
                    <Screenshot
                      asset={app}
                      className="h-40 w-full rounded-lg"
                    />
                    <div className="flex flex-col gap-1 px-2 pb-1 pt-2.5">
                      <div className="truncate text-body font-medium">
                        {app.name}
                      </div>
                      <div className="flex items-center gap-2 text-label text-muted-foreground">
                        {i18nRich("<tag0>edited {value0}</tag0>", {
                          value0: formatRelativeAge(app.updated_at),
                          tag0: (chunks) => <span>{chunks}</span>,
                        })}
                        {app.live ? (
                          <Pill tone="good">{i18nT("live")}</Pill>
                        ) : null}
                      </div>
                    </div>
                  </Link>
                ))}
              </div>
            )}
          </section>

          <section className="flex flex-col gap-2">
            <SectionLabel>{i18nT("Workspaces")}</SectionLabel>
            {assets === null && !assetsFailed ? (
              <div className="text-body text-muted-foreground" role="status">
                {i18nT("Loading workspaces…")}
              </div>
            ) : null}
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {workspaces.map((workspace) => {
                const meta = getAssetKindMeta(workspace.kind);
                return (
                  <Link
                    key={`${workspace.kind}:${workspace.id}`}
                    to={seededChatPath(workspace, projectId)}
                    onClick={(event) => {
                      if (event.metaKey || event.ctrlKey || event.shiftKey)
                        return;
                      event.preventDefault();
                      void openAsset(workspace);
                    }}
                    className={`flex items-center gap-3 px-2.5 py-2 ${TILE}`}
                  >
                    <Screenshot
                      asset={workspace}
                      size="sm"
                      className="h-9 w-16 shrink-0 rounded-md"
                    />
                    <div className="min-w-0">
                      <div className="truncate text-body">{workspace.name}</div>
                      <div className="text-caption text-muted-foreground">
                        {i18nT(meta.displayName)} ·{" "}
                        {formatRelativeAge(workspace.updated_at)}
                      </div>
                    </div>
                  </Link>
                );
              })}
              {assets !== null && workspaces.length === 0 ? (
                <div className="text-body text-muted-foreground">
                  {i18nT("Nothing here yet.")}
                </div>
              ) : null}
            </div>
          </section>
        </div>

        <aside className="hidden w-72 shrink-0 flex-col gap-6 lg:flex">
          <section className="flex min-h-0 flex-col gap-1">
            <SectionLabel>{i18nT("Recent activity")}</SectionLabel>
            <div className="flex max-h-72 flex-col overflow-y-auto">
              {(activity ?? []).map((entry) => (
                <div
                  key={entry.id}
                  className="flex gap-2 border-b border-border/40 py-2 text-label"
                >
                  <span className="w-12 shrink-0 pt-px font-mono text-caption text-muted-foreground/70">
                    {formatRelativeAge(entry.at)}
                  </span>
                  <span className="min-w-0 text-muted-foreground">
                    {entry.actor ? (
                      <span className="text-foreground">{entry.actor} </span>
                    ) : null}
                    {entry.kind === "event" && entry.verb
                      ? formatVerb({
                          id: entry.id,
                          verb: entry.verb,
                          actor_id: null,
                          actor_display_name: entry.actor,
                          project_id: null,
                          asset_kind: null,
                          asset_id: null,
                          payload: entry.payload ?? {},
                          emitted_at: entry.at,
                        })
                      : entry.text}
                  </span>
                </div>
              ))}
              {activity !== null && activity.length === 0 ? (
                <div className="py-2 text-label text-muted-foreground">
                  {i18nT("No recorded activity yet.")}
                </div>
              ) : null}
            </div>
          </section>

          <section className="flex flex-col gap-1">
            <SectionLabel>{i18nT("Recent chats")}</SectionLabel>
            <div className="-mx-2.5 flex flex-col gap-0.5">
              {(conversations ?? []).map((conversation) => (
                <NavItem
                  key={conversation.id}
                  density="compact"
                  to={`/projects/${projectId}/research?conversation=${conversation.id}`}
                  active={false}
                  label={conversation.title ?? i18nT("Untitled")}
                  trailing={
                    <span className="shrink-0 font-mono text-caption text-muted-foreground/70">
                      {formatRelativeAge(
                        conversation.last_message_at ?? conversation.updated_at,
                      )}
                    </span>
                  }
                />
              ))}
              {conversations !== null && conversations.length === 0 ? (
                <div className="px-2.5 py-2 text-label text-muted-foreground">
                  {i18nT("No chats yet.")}
                </div>
              ) : null}
            </div>
          </section>
        </aside>
      </div>

      <form
        className="sticky bottom-0 -mx-6 flex items-center gap-2 border-t border-border bg-background px-6 py-3"
        onSubmit={(event) => {
          event.preventDefault();
          void submitAsk();
        }}
      >
        {askError ? (
          <span className="text-label text-destructive">
            {i18nT("Could not start the chat. Try again.")}
          </span>
        ) : null}
        <input
          value={ask}
          onChange={(event) => setAsk(event.target.value)}
          placeholder={i18nT("Ask anything about {value0}...", {
            value0: activeProject?.name ?? i18nT("this project"),
          })}
          className="h-10 flex-1 rounded-full border border-transparent bg-muted/70 px-4 text-body outline-none transition-colors duration-150 placeholder:text-muted-foreground hover:bg-muted focus:border-ring focus:bg-background"
        />
        <IconAction
          type="submit"
          disabled={!ask.trim() || asking}
          label={i18nT("Send")}
        >
          <IconSend className="size-4" aria-hidden />
        </IconAction>
      </form>
    </div>
  );
}

export default ProjectHomePage;
