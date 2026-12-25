/**
 * The App store: every app template the project can install, and the
 * "Start from an app" view a new project opens on. Picking a template opens
 * its listing in the install walkthrough, which installs into this project.
 */

import { lazy, Suspense, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { EmptyState } from "@/components/ui/empty-state";
import { useSurfaceActive } from "@/components/ui/surface-activity";
import { useI18n } from "@/lib/i18n";
import type { AppTemplate } from "@/modules/app-templates/api";
import { InstalledAppsSection } from "@/modules/app-templates/InstalledApps";
import { featuredTemplates } from "@/modules/app-templates/storeCatalog";
import { TemplateCardGrid } from "@/modules/app-templates/TemplateCard";
import {
  CatalogLoading,
  TemplateStore,
} from "@/modules/app-templates/TemplateStore";
import { useAppTemplateCatalog } from "@/modules/app-templates/useAppTemplateCatalog";
import { useHoldTour } from "@/modules/onboarding/tourStore";

// The install walkthrough loads once a template is picked, so the first page
// a new organization sees carries only the cards.
const InstallAppTemplateDialog = lazy(() =>
  import("@/modules/app-templates/InstallAppTemplateDialog").then(
    (module) => ({ default: module.InstallAppTemplateDialog }),
  ),
);

const LINK_CLASS =
  "font-medium text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

/** The listing and install walkthrough for the template picked on the page. */
function InstallPicked({
  projectId,
  picked,
  onClose,
}: {
  projectId: string;
  picked: AppTemplate | null;
  onClose: () => void;
}) {
  return picked ? (
    <Suspense fallback={null}>
      <InstallAppTemplateDialog
        // A new pick starts a new walkthrough.
        key={picked.id}
        projectId={projectId}
        initialTemplate={picked}
        onClose={onClose}
      />
    </Suspense>
  ) : null;
}

export function ProjectAppStorePage() {
  const { projectId } = useParams<{ projectId: string }>();
  const catalog = useAppTemplateCatalog(projectId ?? null);
  const [picked, setPicked] = useState<AppTemplate | null>(null);
  if (!projectId) return null;
  return (
    <div
      className="flex h-full min-h-0 w-full flex-col px-4 pt-3"
      data-testid="app-store-page"
    >
      <InstalledAppsSection projectId={projectId} />
      <TemplateStore
        projectId={projectId}
        templates={catalog.templates}
        error={catalog.error}
        onRetry={catalog.retry}
        onPick={setPicked}
        gridClassName="flex-1 pb-4"
      />
      <InstallPicked
        projectId={projectId}
        picked={picked}
        onClose={() => setPicked(null)}
      />
    </div>
  );
}

/**
 * What a new project opens on: the featured apps, ready to install, with the
 * empty project and the setup checklist one click away.
 */
export function ProjectStartFromAppPage() {
  const { t: i18nT } = useI18n();
  const { projectId } = useParams<{ projectId: string }>();
  const { templates, error, retry } = useAppTemplateCatalog(projectId ?? null);
  const [picked, setPicked] = useState<AppTemplate | null>(null);
  // This page is a new person's guide; the tour waits until they leave it.
  useHoldTour(useSurfaceActive());
  if (!projectId) return null;
  const base = `/projects/${projectId}`;
  const featured = templates ? featuredTemplates(templates) : null;
  const moreInStore =
    templates !== null && featured !== null && featured.length < templates.length;

  return (
    <div
      className="mx-auto flex h-full w-full max-w-5xl flex-col gap-4 overflow-y-auto px-6 py-6"
      data-testid="start-from-app-page"
    >
      <header className="flex min-w-0 flex-col gap-1">
        <h1 className="text-lg font-semibold">{i18nT("Start from an app")}</h1>
        <p className="break-words text-label text-muted-foreground">
          {i18nT(
            "Install a working app, match it to your own records, and the agent fits the rest. You can change everything later.",
          )}
        </p>
      </header>
      {featured === null ? (
        <CatalogLoading error={error} onRetry={retry} />
      ) : featured.length === 0 ? (
        <EmptyState
          title={i18nT("No apps to start from yet")}
          description={i18nT(
            "Start from an empty project, or follow the setup checklist to build your first app.",
          )}
        />
      ) : (
        <TemplateCardGrid
          projectId={projectId}
          templates={featured}
          onPick={setPicked}
        />
      )}
      <nav
        aria-label={i18nT("Other ways to start")}
        className="flex min-w-0 flex-wrap items-baseline gap-x-4 gap-y-1 text-label"
      >
        {moreInStore ? (
          <Link to={`${base}/store`} className={LINK_CLASS}>
            {i18nT("Browse the App store")}
          </Link>
        ) : null}
        <Link to={`${base}/workspace`} className={LINK_CLASS}>
          {i18nT("Start from an empty project")}
        </Link>
        <Link to={`${base}/setup`} className={LINK_CLASS}>
          {i18nT("Open the setup checklist")}
        </Link>
      </nav>
      <InstallPicked
        projectId={projectId}
        picked={picked}
        onClose={() => setPicked(null)}
      />
    </div>
  );
}
