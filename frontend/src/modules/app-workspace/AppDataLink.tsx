import { Link } from "react-router-dom";
import { IconDatabase } from "@tabler/icons-react";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { Button } from "@/components/ui/button";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { appDataPath } from "./appData";

/** Opens the page listing everything from the ontology the app reads and
 *  where it comes from. Shown only to project admins, who may open it. */
export function AppDataLink({
  projectId,
  workspaceId,
  variant,
}: {
  projectId: string;
  workspaceId: string;
  /** `icon` for the workbench toolbar, `text` inside the publish dialog. */
  variant: "icon" | "text";
}) {
  const { t: i18nT } = useI18n();
  const entitlements = useProjectEntitlements(projectId);
  if (!entitlements.has("project.settings.write")) return null;
  const href = appDataPath(projectId, workspaceId);
  if (variant === "text") {
    return (
      <Button asChild variant="outline" size="xs" className="shrink-0">
        <Link to={href}>
          <IconDatabase />
          {i18nT("See the data this app reads")}
        </Link>
      </Button>
    );
  }
  return (
    <ShellTooltip label={defineSourceText("Data this app reads")}>
      <Button asChild variant="ghost" size="icon-xs" aria-label={i18nT("Data this app reads")}>
        <Link to={href}>
          <IconDatabase />
        </Link>
      </Button>
    </ShellTooltip>
  );
}
