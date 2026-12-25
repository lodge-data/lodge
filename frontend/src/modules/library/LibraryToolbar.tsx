import type { DragEvent, ReactNode } from "react";
import {
  IconDotsVertical,
  IconInfoCircle,
  IconLayoutGrid,
  IconList,
  IconUpload,
} from "@tabler/icons-react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { FolderTree } from "lucide-react";
import { IconAction } from "@/components/ui/icon-action";
import { MENU_WIDTH } from "@/components/ui/menu-kit";
import { SearchField } from "@/components/ui/search-field";
import { SegmentedControl } from "@/components/ui/segmented-control";
import {
  Breadcrumbs,
  Toolbar,
  ToolbarActions,
  type Crumb,
} from "@/components/ui/toolbar";
import { useI18n } from "@/lib/i18n";
import type { FolderOut } from "./api";
import { folderPathSegmentLabels } from "./libraryFormat";
import type { LibraryView } from "./useLibraryData";

export function LibraryToolbar({
  folder,
  view,
  search,
  searching,
  onSearch,
  grid,
  onGrid,
  onTree,
  treeOpen,
  details,
  onDetails,
  onNavigate,
  onDrop,
  newMenu,
  canWrite,
  onUpload,
  jobs,
  overflow,
  viewActions,
}: {
  folder: FolderOut | null;
  view: LibraryView;
  search: string;
  /** A query or filter is active, so results come from the whole project. */
  searching: boolean;
  onSearch: (value: string) => void;
  grid: boolean;
  onGrid: (grid: boolean) => void;
  onTree: () => void;
  treeOpen: boolean;
  details: boolean;
  onDetails: () => void;
  onNavigate: (id: string) => void;
  onDrop: (event: DragEvent, id: string) => void;
  newMenu: ReactNode;
  canWrite: boolean;
  onUpload?: () => void;
  jobs: ReactNode;
  overflow: ReactNode;
  /** Controls that belong to the current view, shown with the view's icons. */
  viewActions?: ReactNode;
}) {
  const { t: i18nT } = useI18n();
  const label =
    view === "apps"
      ? i18nT("Apps")
      : searching
        ? i18nT("Search results")
        : view === "shared"
          ? i18nT("Shared with me")
          : view === "recent"
            ? i18nT("Recent")
            : view === "starred"
              ? i18nT("Starred")
              : view === "trash"
                ? i18nT("Trash")
                : i18nT("Shared files");
  const path =
    (view === "folder" || view === "apps") && folder && !searching
      ? folder.path
      : null;
  // Named as the tree names them, so the root reads "Shared files" both
  // while the folder loads and once it has.
  const labels = path ? folderPathSegmentLabels(path) : [];
  const crumbs: Crumb[] = (path?.segments ?? []).map((segment, index) => ({
    id: segment.id,
    label: labels[index],
    onSelect: () => onNavigate(segment.id),
    drop: { onDrop: (event) => onDrop(event, segment.id) },
  }));
  if (view === "apps" && crumbs.length)
    crumbs.push({ id: "apps", label: i18nT("Apps") });
  return (
    <Toolbar label={i18nT("Library controls")}>
      <IconAction label={i18nT("Folders")} aria-expanded={treeOpen} onClick={onTree}>
        <FolderTree size={20} aria-hidden />
      </IconAction>
      <Breadcrumbs
        label={i18nT("Folder path")}
        crumbs={crumbs}
        title={label}
        currentMenu={canWrite ? newMenu : undefined}
      />
      <SearchField
        data-library-search
        label={i18nT("Search Library")}
        placeholder={i18nT("Search in Library")}
        value={search}
        onValueChange={onSearch}
        className="w-full min-w-44 max-w-80 flex-1 @max-[900px]:order-last @max-[900px]:max-w-none @max-[900px]:basis-full"
      />
      <ToolbarActions>
        {onUpload && (
          <IconAction label={i18nT("Upload files")} onClick={onUpload}>
            <IconUpload size={20} />
          </IconAction>
        )}
        <SegmentedControl
          label={i18nT("Layout")}
          value={grid}
          onChange={onGrid}
          options={[
            { value: false, label: i18nT("List layout"), icon: IconList },
            { value: true, label: i18nT("Grid layout"), icon: IconLayoutGrid },
          ]}
        />
        {viewActions}
        <IconAction
          label={i18nT("View details")}
          pressed={details}
          onClick={onDetails}
        >
          <IconInfoCircle size={20} />
        </IconAction>
        {jobs}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <IconAction
              label={i18nT("More Library options")}
              tooltip={i18nT("More options")}
            >
              <IconDotsVertical size={20} />
            </IconAction>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className={MENU_WIDTH}>
            {overflow}
          </DropdownMenuContent>
        </DropdownMenu>
      </ToolbarActions>
    </Toolbar>
  );
}
