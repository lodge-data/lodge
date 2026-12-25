import { IconPlus } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  PROJECT_WORKSPACE_CREATE_SPECS,
  type ProjectWorkspaceCreateSpec,
} from "@/modules/workspace/projectWorkspaceCreateActions";
import {
  CREATE_REGISTRY,
  type CreateKindSpec,
} from "@/modules/workspace/createKindRegistry";
import { FileLogo } from "@/modules/workspace/runtimeLogos";
import { useState } from "react";
import { useI18n } from "@/lib/i18n";

/** Icon for a create spec. Every kind's mark already lives on its
 *  ``CREATE_REGISTRY`` entry, so the menu looks it up by id instead of
 *  keeping a parallel map that silently renders nothing when a new
 *  kind is added to one list and not the other. Upload is the one spec
 *  with no registry entry — it creates Files, not a workspace. */
function createSpecIcon(specId: string): CreateKindSpec["icon"] {
  if (specId === "upload") return FileLogo;
  return CREATE_REGISTRY.find((entry) => entry.id === specId)?.icon ?? FileLogo;
}

export function ProjectWorkspaceCreateMenu({
  defaultOpen = false,
  onCreate,
}: {
  /** Open on mount. The chrome lazy-loads this menu on the first click
   * of the plus button; without this that click only swapped the real
   * trigger in and the operator had to click a second time. */
  defaultOpen?: boolean;
  onCreate: (spec: ProjectWorkspaceCreateSpec) => void | Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(defaultOpen);

  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <DropdownMenuTrigger asChild>
        <Button
          size="icon-sm"
          data-testid="workspace-new"
          aria-label={i18nT("New asset")}
          title={i18nT("New")}
        >
          <IconPlus className="h-4 w-4" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {PROJECT_WORKSPACE_CREATE_SPECS.map((spec) => {
          const Icon = createSpecIcon(spec.iconKind ?? spec.id);
          return (
            <DropdownMenuItem
              key={spec.id}
              data-testid={`workspace-new-${spec.id}`}
              onSelect={() => onCreate(spec)}
              className="gap-2"
            >
              <Icon className="h-4 w-4 shrink-0" />
              <span>{i18nT(spec.label)}</span>
            </DropdownMenuItem>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
