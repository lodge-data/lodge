import { IconExternalLink, IconLock, IconUsers } from "@tabler/icons-react";
import {
  DetailsPanel,
  DetailsSection,
  Fact,
  Facts,
  PillButton,
} from "@/components/ui/details-panel";
import { useI18n } from "@/lib/i18n";
import {
  AssetAnnotationEditor,
  AssetAnnotationSummary,
} from "@/modules/workspace/AssetAnnotations";
import type { LibraryItem } from "./api";
import { ItemMark, type RowOwner } from "./LibraryRow";
import {
  formatItemSize,
  isFolderItem,
  itemKind,
  kindMeta,
  folderLabel,
  folderPathLabel,
} from "./libraryFormat";

export function LibraryDetails({
  projectId,
  item,
  owner,
  canWrite,
  onAnnotationsChanged,
  onClose,
  onOpen,
  onShare,
  onInfo,
}: {
  projectId: string;
  item: LibraryItem;
  owner: RowOwner | null;
  canWrite: boolean;
  /** A tag or note on this item was saved. */
  onAnnotationsChanged: () => void;
  onClose: () => void;
  onOpen: () => void;
  onShare: () => void;
  onInfo: () => void;
}) {
  const { t: i18nT } = useI18n();
  const meta = kindMeta(item);
  const kind = isFolderItem(item)
    ? i18nT("Folder")
    : itemKind(item) === "shortcut"
      ? i18nT("Shortcut")
      : i18nT(meta.displayName);
  const picture = item.asset?.screenshot_url ?? item.asset?.avatar_url ?? null;
  const size = formatItemSize(item);
  const when = (value: string) =>
    new Date(value).toLocaleString(undefined, {
      dateStyle: "medium",
      timeStyle: "short",
    });
  return (
    <DetailsPanel
      data-library-details=""
      label={i18nT("Details")}
      mark={<ItemMark item={item} size={22} />}
      title={folderLabel(item.folder_kind, item.name)}
      onClose={onClose}
    >
      <div
        className={`grid aspect-[4/3] place-items-center overflow-hidden rounded-xl ${picture ? "bg-background" : meta.accentBgClass}`}
      >
        {picture ? (
          <img
            src={picture}
            alt=""
            className="size-full object-cover object-top"
          />
        ) : (
          <ItemMark item={item} size={64} />
        )}
      </div>
      <DetailsSection title={i18nT("Who has access")}>
        <div className="flex items-center gap-2 text-body text-muted-foreground">
          {item.restricted ? <IconLock size={16} /> : <IconUsers size={16} />}
          {item.restricted
            ? i18nT("Restricted")
            : i18nT("Everyone in this project")}
        </div>
        <PillButton onClick={onShare}>{i18nT("Manage access")}</PillButton>
      </DetailsSection>
      {item.asset && (
        <DetailsSection title={i18nT("Tags and note")}>
          {canWrite ? (
            <AssetAnnotationEditor
              projectId={projectId}
              kind={item.asset.kind}
              assetId={item.asset.id}
              tags={item.asset.tags}
              onChanged={onAnnotationsChanged}
            />
          ) : item.asset.tags.length > 0 || item.note ? (
            <div className="space-y-2">
              <AssetAnnotationSummary
                name={item.name}
                tags={item.asset.tags}
                note={null}
              />
              {item.note && (
                <p className="whitespace-pre-wrap break-words text-body text-muted-foreground">
                  {item.note}
                </p>
              )}
            </div>
          ) : (
            <p className="text-body text-muted-foreground">
              {i18nT("No tags or note")}
            </p>
          )}
        </DetailsSection>
      )}
      <DetailsSection
        className="space-y-3"
        title={
          isFolderItem(item) ? i18nT("Folder details") : i18nT("File details")
        }
      >
        <Facts>
          <Fact label={i18nT("Type")}>{kind}</Fact>
          {size && <Fact label={i18nT("Size")}>{size}</Fact>}
          {item.path && (
            <Fact label={i18nT("Location")}>{folderPathLabel(item.path)}</Fact>
          )}
          {owner && (
            <Fact label={i18nT("Owner")}>
              {owner.mine ? i18nT("me") : owner.label}
            </Fact>
          )}
          {item.shortcut && (
            <Fact label={i18nT("Opens")}>{item.shortcut.name}</Fact>
          )}
          <Fact label={i18nT("Modified")}>{when(item.modified_at)}</Fact>
          <Fact label={i18nT("Created")}>{when(item.created_at)}</Fact>
          {item.trashed_at && (
            <Fact label={i18nT("Trashed")}>{when(item.trashed_at)}</Fact>
          )}
        </Facts>
      </DetailsSection>
      <div className="flex flex-wrap gap-2">
        <PillButton tone="primary" onClick={onOpen}>
          {i18nT("Open")}
        </PillButton>
        {item.asset && (
          <PillButton onClick={onInfo}>
            {i18nT("Full details")}
            <IconExternalLink size={14} />
          </PillButton>
        )}
      </div>
    </DetailsPanel>
  );
}
