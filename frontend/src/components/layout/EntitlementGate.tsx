import type { ReactNode } from "react";
import type { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { useI18n } from "@/lib/i18n";

export type ProjectEntitlements = ReturnType<typeof useProjectEntitlements>;

/** Holds a project route until its entitlements are known. */
export function EntitlementGate({
  entitlements,
  children,
}: {
  entitlements: ProjectEntitlements;
  children: ReactNode;
}) {
  const { t } = useI18n();
  if (entitlements.loading) {
    return <p role="status">{t("Checking project access…")}</p>;
  }
  if (entitlements.error) {
    return (
      <div role="alert">
        {entitlements.error.message}{" "}
        <button onClick={entitlements.retry}>{t("Retry")}</button>
      </div>
    );
  }
  return children;
}
