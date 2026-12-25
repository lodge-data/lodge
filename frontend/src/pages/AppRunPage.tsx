import { useParams } from "react-router-dom";
import { AppWorkspace } from "@/modules/app-workspace/AppWorkspace";
import { useProjectBranch } from "@/modules/branches/ProjectBranchContext";
import { useI18n } from "@/lib/i18n";
import { useState } from "react";
import { useAuth } from "@/providers/AuthProvider";
import { AppsBar } from "./AppsBar";

/** Authenticated native host; app and SDK access use the caller's permissions. */
export function AppRunPage() {
  const { projectId, workspaceId } = useParams();
  const { isBranch } = useProjectBranch();
  const { t: i18nT } = useI18n();
  const [appName, setAppName] = useState<string | null>(null);
  const { user } = useAuth();
  return (
    <main className="ph-no-capture flex h-dvh min-w-0 flex-col overflow-hidden bg-background">
      <AppsBar
        appName={appName ?? ""}
        viewer={{ kind: "member", name: user?.display_name || user?.email }}
      />
      {isBranch && (
        <div className="shrink-0 border-b px-3 py-1 text-xs">
          {i18nT("Test version")}
        </div>
      )}
      {/* The app alone, without the bar above it: what the screenshot
          service captures as the app's thumbnail. */}
      <div className="min-h-0 flex-1" data-snapshot-target>
        <AppWorkspace
          key={`${projectId}:${workspaceId}`}
          initialData={{ workspace_id: workspaceId }}
          expectedProjectId={projectId}
          presentation="app"
          onNameLoaded={setAppName}
        />
      </div>
    </main>
  );
}
