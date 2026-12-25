import { useI18n } from "@/lib/i18n";
import type { ModelDeployment } from "./api";

export function ModelDeploymentStatus({
  deployment,
}: {
  deployment: ModelDeployment;
}) {
  const { t } = useI18n();
  const phases: Record<string, string> = {
    publishing_serving_artifacts: t("Preparing model files"),
    waiting_for_provider_creation: t("Starting model server"),
    waiting_for_provider: t("Loading and warming model"),
  };
  const label =
    deployment.status === "ready"
      ? t("Available on demand")
      : deployment.status === "provisioning"
        ? (phases[deployment.phase] ?? t("Preparing model"))
        : deployment.status === "queued"
          ? t("Waiting to start")
          : deployment.status;
  return (
    <span className="block min-w-0 break-words">
      <span
        className={
          deployment.status === "failed" ? "text-destructive" : "font-medium"
        }
      >
        {label}
      </span>
      {deployment.status === "failed" && deployment.terminal_error_message ? (
        <span className="block text-caption text-destructive">
          {deployment.terminal_error_message}
        </span>
      ) : null}
      {deployment.status === "ready" ? (
        <span className="block text-caption text-muted-foreground">
          {t("Starts again after idle")}
        </span>
      ) : null}
    </span>
  );
}
