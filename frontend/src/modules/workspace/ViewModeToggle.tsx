import {
  ShellLayoutGridIcon,
  ShellListIcon,
} from "@/components/layout/ShellIcons";
import { cn } from "@/lib/utils";
import { defineSourceText, useI18n } from "@/lib/i18n";

export type WorkspaceViewMode = "list" | "grid";

interface ViewModeToggleProps {
  value: WorkspaceViewMode;
  onChange: (next: WorkspaceViewMode) => void;
}

/** Compact two-position segmented control for switching between the
 * dense workbench list and the thumbnail grid. Exposed as a separate
 * component so the same control can sit in the header AND be toggled
 * by global keyboard shortcuts (``g`` / ``l``) without prop drilling
 * the toggle handler everywhere. */
export function ViewModeToggle({ value, onChange }: ViewModeToggleProps) {
  const { t: i18nT } = useI18n();
  return (
    <div
      role="radiogroup"
      aria-label={i18nT("View mode")}
      className="border-border bg-background inline-flex h-8 items-center rounded-md border p-0.5"
      data-testid="workspace-view-toggle"
    >
      <Button
        active={value === "list"}
        onClick={() => onChange("list")}
        label={defineSourceText("List view")}
        testId="workspace-view-list"
      >
        <ShellListIcon className="h-3.5 w-3.5" />
      </Button>
      <Button
        active={value === "grid"}
        onClick={() => onChange("grid")}
        label={defineSourceText("Grid view")}
        testId="workspace-view-grid"
      >
        <ShellLayoutGridIcon className="h-3.5 w-3.5" />
      </Button>
    </div>
  );
}

function Button({
  active,
  onClick,
  label,
  testId,
  children,
}: {
  active: boolean;
  onClick: () => void;
  label: string;
  testId: string;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={active}
      aria-label={label}
      onClick={onClick}
      data-testid={testId}
      data-active={active}
      className={cn(
        "inline-flex h-7 items-center justify-center rounded px-2 transition-colors",
        active
          ? "bg-muted text-foreground"
          : "text-muted-foreground hover:text-foreground",
      )}
    >
      {children}
    </button>
  );
}
