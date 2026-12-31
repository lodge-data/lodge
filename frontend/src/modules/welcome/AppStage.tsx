import { lazy, Suspense } from "react";

const AppWorkspace = lazy(() =>
  import("@/modules/app-workspace/AppWorkspace").then((module) => ({
    default: module.AppWorkspace,
  })),
);

/** The app being built, running where only the AI sees it. An app runs in the
 * person's browser, and this page is the one they have open, so without this
 * the AI cannot try what it built and stops to ask for the app to be opened.
 * On screen and not hidden, since a browser does not run pictures, maps or
 * timers in a frame that is. */
export function AppStage({ projectId, appId }: { projectId: string; appId: string }) {
  return (
    <div
      aria-hidden="true"
      inert
      className="pointer-events-none fixed inset-0 -z-10 h-[800px] w-[1280px] opacity-[0.01]"
    >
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
