import { lazy, Suspense, useState } from "react";
import {
  ShellChevronDownIcon,
  ShellFolderIcon,
} from "@/components/layout/ShellIcons";
import { useActiveProject } from "@/hooks/useActiveProject";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface ProjectSwitcherProps {
  readOnly?: boolean;
}

const ProjectSwitcherMenu = lazy(() =>
  import("@/components/layout/ProjectSwitcherMenu").then((module) => ({
    default: module.ProjectSwitcherMenu,
  })),
);

export function ProjectSwitcher({ readOnly = false }: ProjectSwitcherProps) {
  const { activeProject, activeProjectId } = useActiveProject();
  const [showMenu, setShowMenu] = useState(false);
  const [openOnLoad, setOpenOnLoad] = useState(false);
  const label =
    activeProject?.name ?? (activeProjectId ? defineSourceText("Current project") : defineSourceText("No project"));

  if (showMenu) {
    return (
      <Suspense fallback={<ProjectSwitcherTrigger label={label} />}>
        <ProjectSwitcherMenu readOnly={readOnly} initialOpen={openOnLoad} />
      </Suspense>
    );
  }

  return (
    <ProjectSwitcherTrigger
      label={label}
      onClick={() => {
        setOpenOnLoad(true);
        setShowMenu(true);
      }}
    />
  );
}

function ProjectSwitcherTrigger({
  label,
  onClick,
}: {
  label: string;
  onClick?: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <button
      type="button"
      className="inline-flex h-7 max-w-56 shrink-0 items-center justify-center gap-2 rounded-sm px-2.5 text-sm font-medium whitespace-nowrap transition-colors hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      onClick={onClick}
      aria-label={i18nT("Project: {value0}", { value0: label })}
    >
      <ShellFolderIcon className="h-4 w-4" />
      <span className="max-w-40 truncate">{label}</span>
      <ShellChevronDownIcon className="h-3 w-3 text-muted-foreground" />
    </button>
  );
}
