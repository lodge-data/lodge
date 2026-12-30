import { IconChevronDown } from "@tabler/icons-react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { OperationsRuntimeView } from "@/modules/operations/OperationsRuntimeView";
import { DataBrowser } from "@/modules/data-browser/DataBrowser";
import { useI18n } from "@/lib/i18n";
import type { StudioSectionProps } from "./api";

export function ExploreSection({
  projectId,
  workspaceId,
  refreshToken,
  navigatePayload,
  onNavigate,
}: StudioSectionProps) {
  const { t: i18nT } = useI18n();
  const operations = navigatePayload?.tab !== "records";
  const viewControl = (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md px-2 text-sm font-semibold hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-ring"
        >
          {operations ? i18nT("Work items") : i18nT("Items")}
          <IconChevronDown
            size={14}
            aria-hidden
            className="text-muted-foreground"
          />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start">
        <DropdownMenuRadioGroup
          aria-label={i18nT("Data view")}
          value={operations ? "operations" : "records"}
          onValueChange={(tab) => onNavigate("runtime", { tab })}
        >
          <DropdownMenuRadioItem value="records">
            {i18nT("Items")}
          </DropdownMenuRadioItem>
          <DropdownMenuRadioItem value="operations">
            {i18nT("Work items")}
          </DropdownMenuRadioItem>
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
  return (
    <div className="flex h-full min-h-0 min-w-0 flex-1 overflow-hidden">
      {operations ? (
        <OperationsRuntimeView
          viewControl={viewControl}
          workspaceId={workspaceId}
          projectId={projectId}
          refreshKey={refreshToken}
          onOpenModel={(entityType) =>
            onNavigate("schema", {
              tab: "entity-types",
              entityType: entityType || undefined,
            })
          }
        />
      ) : (
        <DataBrowser
          viewControl={viewControl}
          key={projectId}
          refreshToken={refreshToken}
          projectId={projectId}
          initialType={navigatePayload?.entityType}
          onDefinition={(entityType) =>
            onNavigate("schema", { tab: "entity-types", entityType })
          }
          onKinds={() => onNavigate("schema", { tab: "entity-types" })}
        />
      )}
    </div>
  );
}
