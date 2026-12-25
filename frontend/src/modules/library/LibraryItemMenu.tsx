import {
  IconTag,
  IconArrowBackUp,
  IconArrowUpRight,
  IconCopy,
  IconDownload,
  IconExternalLink,
  IconEye,
  IconFolderShare,
  IconFolderSymlink,
  IconInfoCircle,
  IconInfoSquareRounded,
  IconLink,
  IconPencil,
  IconScissors,
  IconShare,
  IconStar,
  IconStarOff,
  IconTrash,
  IconWorldUpload,
  IconFolderPlus,
  IconUpload,
} from "@tabler/icons-react";
import { MenuHint, MenuRow, menuKit } from "@/components/ui/menu-kit";
import {
  PROJECT_WORKSPACE_CREATE_SPECS,
  type ProjectWorkspaceCreateSpec,
} from "@/modules/workspace/projectWorkspaceCreateActions";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import { hasSeparateInfo } from "@/modules/workspace/useOpenAsset";
import { useI18n } from "@/lib/i18n";
import type { LibraryItem } from "./api";
import { LIBRARY_SHORTCUTS } from "./libraryFormat";
import { supportsTransfer } from "./selection";

export type LibraryCommand =
  | "open"
  | "open-tab"
  | "rename"
  | "move"
  | "shortcut"
  | "copy"
  | "star"
  | "share"
  | "details"
  | "info"
  | "download"
  | "trash"
  | "restore"
  | "delete"
  | "copy-link"
  | "copy-name"
  | "cut"
  | "copy-items"
  | "annotate";

/** The asset kind whose mark represents each "New" entry. */
const CREATE_KIND: Record<string, string> = {
  network: "network_workspace",
  document_workspace: "document_workspace",
  video: "video_workspace",
  spreadsheet: "spreadsheet_workspace",
  transform: "transform",
  workflow_automation: "workflow_automation",
  ontology: "ontology_workspace",
  app: "app_workspace",
  model: "model",
  python_transform: "transform",
};

function CreateIcon({ id }: { id: string }) {
  if (id === "upload")
    return <IconUpload size={16} className="shrink-0 text-muted-foreground" />;
  const meta = getAssetKindMeta(CREATE_KIND[id] ?? id);
  return (
    <span
      className={`grid size-4 shrink-0 place-items-center ${meta.accentTextClass}`}
    >
      <meta.Icon size={16} />
    </span>
  );
}

export function LibraryItemMenu({
  context = false,
  items,
  trash,
  canWrite,
  canPublish = false,
  onCommand,
  onPublish,
}: {
  context?: boolean;
  items: LibraryItem[];
  trash: boolean;
  canWrite: boolean;
  canPublish?: boolean;
  onCommand: (command: LibraryCommand) => void;
  onPublish?: (item: LibraryItem) => void;
}) {
  const { t: i18nT } = useI18n();
  const { Item, Separator, Sub, SubTrigger, SubContent } = menuKit(context);
  const single = items.length === 1;
  const choice = items[0];
  const none = !items.length;
  if (trash)
    return (
      <>
        <Item
          onSelect={() => onCommand("restore")}
          disabled={none || !canWrite}
        >
          <MenuRow icon={IconArrowBackUp} label={i18nT("Restore")} />
        </Item>
        <Item
          onSelect={() => onCommand("delete")}
          disabled={none || !canWrite}
          className="text-destructive"
        >
          <MenuRow icon={IconTrash} label={i18nT("Delete forever")} />
        </Item>
      </>
    );
  const allStarred = !none && items.every((item) => item.starred);
  const canDownload = supportsTransfer(items, "download");
  const canCopy = supportsTransfer(items, "copy");
  return (
    <>
      <Item onSelect={() => onCommand("open")} disabled={none}>
        <MenuRow
          icon={IconEye}
          label={i18nT("Open")}
          hint={LIBRARY_SHORTCUTS.open}
        />
      </Item>
      <Item onSelect={() => onCommand("open-tab")} disabled={none}>
        <MenuRow icon={IconExternalLink} label={i18nT("Open in new tab")} />
      </Item>
      {single &&
        choice.type !== "folder" &&
        hasSeparateInfo(choice.shortcut?.type ?? choice.type) && (
          <Item onSelect={() => onCommand("info")}>
            <MenuRow
              icon={IconInfoSquareRounded}
              label={i18nT("Open info page")}
            />
          </Item>
        )}
      <Separator />
      {canDownload && (
        <Item onSelect={() => onCommand("download")}>
          <MenuRow icon={IconDownload} label={i18nT("Download")} />
        </Item>
      )}
      {canWrite && (
        <Item
          onSelect={() => onCommand("rename")}
          disabled={!single || choice.type === "published_dataset"}
        >
          <MenuRow
            icon={IconPencil}
            label={i18nT("Rename")}
            hint={LIBRARY_SHORTCUTS.rename}
          />
        </Item>
      )}
      {canWrite && single && choice.asset && (
        <Item onSelect={() => onCommand("annotate")}>
          <MenuRow icon={IconTag} label={i18nT("Tags and note")} />
        </Item>
      )}
      {canWrite && canCopy && (
        <Item onSelect={() => onCommand("copy")}>
          <MenuRow icon={IconCopy} label={i18nT("Make a copy")} />
        </Item>
      )}
      {canWrite && (
        <Item onSelect={() => onCommand("cut")}>
          <MenuRow
            icon={IconScissors}
            label={i18nT("Cut")}
            hint={LIBRARY_SHORTCUTS.cut}
          />
        </Item>
      )}
      {canCopy && (
        <Item onSelect={() => onCommand("copy-items")}>
          <MenuRow
            icon={IconCopy}
            label={i18nT("Copy")}
            hint={LIBRARY_SHORTCUTS.copy}
          />
        </Item>
      )}
      <Separator />
      <Item onSelect={() => onCommand("share")} disabled={!single}>
        <MenuRow icon={IconShare} label={i18nT("Share")} />
      </Item>
      <Item onSelect={() => onCommand("copy-link")} disabled={none}>
        <MenuRow icon={IconLink} label={i18nT("Copy link")} />
      </Item>
      <Sub>
        <SubTrigger disabled={none}>
          <IconFolderShare
            size={16}
            className="shrink-0 text-muted-foreground"
          />
          <span className="flex-1">{i18nT("Organize")}</span>
        </SubTrigger>
        <SubContent className="w-56">
          {canWrite && (
            <Item onSelect={() => onCommand("move")}>
              <MenuRow icon={IconFolderSymlink} label={i18nT("Move to")} />
            </Item>
          )}
          {canWrite && (
            <Item onSelect={() => onCommand("shortcut")}>
              <MenuRow icon={IconArrowUpRight} label={i18nT("Add shortcut")} />
            </Item>
          )}
          <Item onSelect={() => onCommand("star")}>
            <MenuRow
              icon={allStarred ? IconStarOff : IconStar}
              label={
                allStarred
                  ? i18nT("Remove from Starred")
                  : i18nT("Add to Starred")
              }
            />
          </Item>
          {canWrite && canPublish && single && choice?.asset && (
            <>
              <Separator />
              <Item onSelect={() => onPublish?.(choice)}>
                <MenuRow icon={IconWorldUpload} label={i18nT("Publish")} />
              </Item>
            </>
          )}
        </SubContent>
      </Sub>
      <Item onSelect={() => onCommand("details")} disabled={!single}>
        <MenuRow icon={IconInfoCircle} label={i18nT("Details")} />
      </Item>
      {canWrite && (
        <>
          <Separator />
          <Item
            onSelect={() => onCommand("trash")}
            disabled={none}
            className="text-destructive [&_svg]:text-destructive"
          >
            <MenuRow
              icon={IconTrash}
              label={i18nT("Move to trash")}
              hint={LIBRARY_SHORTCUTS.trash}
            />
          </Item>
        </>
      )}
    </>
  );
}

export function LibraryNewMenu({
  context = false,
  onFolder,
  onUploadFolder,
  onCreate,
}: {
  context?: boolean;
  onFolder: () => void;
  onUploadFolder: () => void;
  onCreate: (spec: ProjectWorkspaceCreateSpec) => void;
}) {
  const { t: i18nT } = useI18n();
  const { Item, Separator } = menuKit(context);
  return (
    <>
      <Item onSelect={onFolder}>
        <MenuRow icon={IconFolderPlus} label={i18nT("New folder")} />
      </Item>
      <Separator />
      {PROJECT_WORKSPACE_CREATE_SPECS.map((spec, index) => (
        <Item key={spec.id} onSelect={() => onCreate(spec)}>
          <CreateIcon id={spec.iconKind ?? spec.id} />
          <span className="min-w-0 flex-1 truncate">{i18nT(spec.label)}</span>
          {index === 0 && <MenuHint>{LIBRARY_SHORTCUTS.upload}</MenuHint>}
        </Item>
      ))}
      <Item onSelect={onUploadFolder}>
        <MenuRow icon={IconUpload} label={i18nT("Upload folder")} />
      </Item>
    </>
  );
}
