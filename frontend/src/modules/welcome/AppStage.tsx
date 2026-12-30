import { lazy, Suspense } from "react";

const AppWorkspace = lazy(() =>
  import("@/modules/app-workspace/AppWorkspace").then((module) => ({
    default: module.AppWorkspace,
  })),
);

/** The app being built, running where only the AI sees it. An app runs in the
 * person's browser, and this page is the one they have open, so without this
 * the AI cannot try what it built and stops to ask for the app to be opened. */
export function AppStage({ projectId, appId }: { projectId: string; appId: string }) {
  return (
    <div className="lw-stage" aria-hidden="true" inert>
      <Suspense fallback={null}>
        <AppWorkspace
          key={appId}
          initialData={{ workspace_id: appId }}
          expectedProjectId={projectId}
        />
      </Suspense>
    </div>
  );
}
