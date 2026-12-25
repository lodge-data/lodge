import { useEffect } from "react";
import { Navigate, useParams } from "react-router-dom";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { useOpenProjectStudio } from "@/modules/ontology-studio/useOpenProjectStudio";
import { useI18n } from "@/lib/i18n";

/** Existing Data links enter the project's Ontology Studio. */
export function ProjectDataPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const entitlements = useProjectEntitlements(projectId);
  const canUseAgent = entitlements.has("agent.use");
  const openStudio = useOpenProjectStudio(projectId);
  const { t: i18nT } = useI18n();
  useEffect(() => {
    if (canUseAgent) void openStudio();
  }, [openStudio, canUseAgent]);
  if (entitlements.error)
    return (
      <div role="alert">
        {entitlements.error.message}{" "}
        <button onClick={entitlements.retry}>{i18nT("Retry")}</button>
      </div>
    );
  if (!entitlements.loading && !canUseAgent && projectId)
    return <Navigate to={`/projects/${projectId}/workspace`} replace />;
  return (
    <div
      className="h-full"
      aria-busy="true"
      aria-label={i18nT("Opening Data Map")}
    />
  );
}
