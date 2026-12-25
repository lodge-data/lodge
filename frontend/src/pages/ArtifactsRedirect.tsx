import { IconFolder, IconLoader2 } from "@tabler/icons-react";
import { useEffect, useMemo, useState } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { apiFetch } from "@/api/client";
import { useActiveProject } from "@/hooks/useActiveProject";
import {
  DEFAULT_AUTHENTICATED_PROJECT_SUFFIX,
  projectScopedPath,
} from "./projectScopedPath";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { useAuth } from "@/providers/AuthProvider";

interface ProjectScopedRedirectProps {
  /** Path suffix to append after ``/projects/{id}``. Examples:
   * ``"/workspace"``, ``"/research"``. */
  suffix: string;
  /** Empty-state copy when the user has zero projects. */
  emptyMessage?: string;
}

/** Top-level entry that bounces a project-less URL (``/artifacts``,
 * ``/research``) onto its project-scoped equivalent.
 *
 * Each project is its own self-contained workspace — its own assets,
 * transforms, conversations, members. Routing the legacy top-level
 * URLs through this component is what makes the project sub-nav reachable:
 * the sub-nav only mounts on ``/projects/:id/...`` URLs, so without this
 * redirect users were stranded on a sub-nav-less route with no way to enter
 * the rest of the project surfaces.
 *
 * Preserves the inbound query string (``?conversation=...``,
 * ``?q=...``, etc.) so deep links keep working through the bounce.
 *
 * Three render states:
 * - ``loading``: project list is still being fetched. Show a spinner
 *   so we don't briefly route to ``/projects/null/...``.
 * - ``empty``: user has zero accessible projects. Show a one-line
 *   pointer at the top-bar switcher's "New project" action. Always
 *   possible for a freshly seeded tenant or after deleting all
 *   projects.
 * - ``ready``: replace-redirect to the scoped URL. ``replace`` keeps
 *   the bounce out of the back-button history. */
function ProjectScopedRedirect({
  suffix,
  emptyMessage = defineSourceText("Use the project switcher in the top bar to create one."),
}: ProjectScopedRedirectProps) {
  const { t: i18nT } = useI18n();
  const { activeProjectId, loading, projects } = useActiveProject();
  const { search } = useLocation();
  const conversationId = useMemo(
    () => new URLSearchParams(search).get("conversation"),
    [search],
  );
  const shouldResolveConversationProject =
    suffix === "/research" && !!conversationId;
  const [conversationProject, setConversationProject] = useState<{
    conversationId: string;
    projectId: string | null;
    resolved: boolean;
  } | null>(null);

  useEffect(() => {
    if (!shouldResolveConversationProject || !conversationId) return;
    let cancelled = false;
    apiFetch<{ project_id: string }>(
      `/research/conversations/${conversationId}/metadata`,
    )
      .then((payload) => {
        if (!cancelled) {
          setConversationProject({
            conversationId,
            projectId: payload.project_id,
            resolved: true,
          });
        }
      })
      .catch(() => {
        if (!cancelled) {
          setConversationProject({
            conversationId,
            projectId: null,
            resolved: true,
          });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [conversationId, shouldResolveConversationProject]);

  const resolvingConversationProject =
    shouldResolveConversationProject &&
    (!conversationProject ||
      conversationProject.conversationId !== conversationId ||
      !conversationProject.resolved);

  if (loading || resolvingConversationProject) {
    return (
      <div
        className="text-muted-foreground flex h-full items-center justify-center gap-2 text-sm"
        data-testid="project-redirect-loading"
      >
        <IconLoader2 className="h-4 w-4 animate-spin" />
        {i18nT("Loading workspace…")}
      </div>
    );
  }
  if (!activeProjectId || projects.length === 0) {
    return (
      <div
        className="text-muted-foreground flex h-full flex-col items-center justify-center gap-2 text-center"
        data-testid="project-redirect-empty"
      >
        <IconFolder className="h-8 w-8" />
        <p className="font-medium">{i18nT("No projects yet.")}</p>
        <p className="text-sm">{emptyMessage}</p>
      </div>
    );
  }
  const targetProjectId = conversationProject?.projectId ?? activeProjectId;
  return (
    <Navigate
      to={projectScopedPath(targetProjectId, suffix, search)}
      replace
    />
  );
}

type Landing = "platform" | "apps" | null;

/**
 * Where signing in lands: the platform for people who work in it (they change
 * something in a project, or administer the organization), the Apps page for
 * everyone else. A deep link's query, an administrator, and an answer that
 * cannot be read all keep the platform, as before.
 */
export function HomeRedirect() {
  const { t: i18nT } = useI18n();
  const { user } = useAuth();
  const { search } = useLocation();
  const [landing, setLanding] = useState<Landing>(() =>
    user?.is_admin || search ? "platform" : null,
  );

  useEffect(() => {
    if (landing !== null) return;
    let active = true;
    apiFetch<{ platform?: boolean }>("/apps?include_apps=false")
      .then((directory) => {
        if (active) setLanding(directory.platform === false ? "apps" : "platform");
      })
      .catch(() => {
        if (active) setLanding("platform");
      });
    return () => {
      active = false;
    };
  }, [landing]);

  useEffect(() => {
    // The Apps page is its own page, outside this app's routes.
    if (landing === "apps") window.location.replace("/apps");
  }, [landing]);

  if (landing !== "platform") {
    return (
      <div
        className="text-muted-foreground flex h-full items-center justify-center gap-2 text-sm"
        data-testid="home-landing-loading"
      >
        <IconLoader2 className="h-4 w-4 animate-spin" />
        {i18nT("Loading…")}
      </div>
    );
  }
  return (
    <ProjectScopedRedirect suffix={DEFAULT_AUTHENTICATED_PROJECT_SUFFIX} />
  );
}

export function ArtifactsRedirect() {
  return <ProjectScopedRedirect suffix="/workspace" />;
}

export function ResearchRedirect() {
  return <ProjectScopedRedirect suffix="/research" />;
}
