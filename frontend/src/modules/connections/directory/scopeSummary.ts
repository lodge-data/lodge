import { IconBuilding, IconFolders, IconLock } from "@tabler/icons-react";
import type { ComponentType } from "react";

import { defineSourceText } from "@/lib/i18n";
import type { ConnectionAccess } from "@/modules/admin/connectors/connectorSetup/types";

export interface ScopeSummary {
  Icon: ComponentType<{ className?: string }>;
  /** Short and loud: who can use it. */
  title: string;
  /** One sentence that leaves no doubt about what that means. */
  detail: string;
  className: string;
}

/**
 * Who can use a connection, in words nobody can misread. Every connection
 * card and page leads with this, because "whose login is this and who can
 * use it" is the question people get wrong.
 */
export function scopeSummary(
  access: Pick<ConnectionAccess, "audience" | "project_ids">,
  {
    ownerName,
    isOwner,
    projectNames,
  }: {
    ownerName?: string | null;
    isOwner: boolean;
    projectNames: Map<string, string>;
  },
): ScopeSummary {
  if (access.audience === "tenant")
    return {
      Icon: IconBuilding,
      title: defineSourceText("Everyone in your organization"),
      detail: defineSourceText(
        "Anyone in your organization can use it in any project.",
      ),
      className:
        "border-emerald-500/40 bg-emerald-500/10 text-emerald-800 dark:text-emerald-300",
    };
  if (access.audience === "projects") {
    const names = access.project_ids.map(
      (id) => projectNames.get(id) ?? defineSourceText("a project you can't open"),
    );
    return {
      Icon: IconFolders,
      title:
        names.length === 1
          ? defineSourceText("Shared with {value0}", { value0: names[0] })
          : defineSourceText("Shared with {value0} projects", {
              value0: names.length,
            }),
      detail: defineSourceText("Members of {value0} can use it.", {
        value0: names.join(", "),
      }),
      className:
        "border-sky-500/40 bg-sky-500/10 text-sky-800 dark:text-sky-300",
    };
  }
  return {
    Icon: IconLock,
    title: isOwner
      ? defineSourceText("Only you")
      : defineSourceText("Only {value0}", {
          value0: ownerName ?? defineSourceText("its owner"),
        }),
    detail: isOwner
      ? defineSourceText("Nobody else can use your login, in any project.")
      : defineSourceText("Nobody else can use this login."),
    className:
      "border-amber-500/40 bg-amber-500/10 text-amber-800 dark:text-amber-300",
  };
}
