import {
  IconAlertTriangle,
  IconBrandGoogleDrive,
  IconChevronRight,
  IconExternalLink,
  IconFile,
  IconFolder,
  IconTag,
} from "@tabler/icons-react";

import { defineSourceText } from "@/lib/i18n";
import type { ItemKind } from "./resourcePickers";
import type { ItemPath } from "./useLoginPaths";

/**
 * One chosen item, shown where it lives: "My Drive › Clients › Roster".
 * Never an id: before the lookup returns it shows the saved name, and an
 * item the login can no longer see says so in words.
 */
export function ReachItem({
  label,
  path,
  loading,
  kind,
  url,
}: {
  /** Name saved when it was picked, if any. */
  label?: string;
  path?: ItemPath;
  loading?: boolean;
  /** What it is when there is no lookup (a channel, a project…). */
  kind: ItemKind;
  /** Where it opens in the provider's app, when that follows from its id. */
  url?: string | null;
}) {
  if (path && !path.found)
    return (
      <span className="flex items-center gap-2 text-muted-foreground">
        <IconAlertTriangle className="size-4 shrink-0 text-amber-600" />
        {label
          ? defineSourceText("{value0} (this login can no longer see it)", {
              value0: label,
            })
          : defineSourceText("An item this login can no longer see")}
      </span>
    );
  const shownKind = path?.kind ?? kind;
  const Icon =
    shownKind === "drive"
      ? IconBrandGoogleDrive
      : shownKind === "folder"
        ? IconFolder
        : shownKind === "file"
          ? IconFile
          : IconTag;
  const name =
    path?.name ??
    label ??
    (loading
      ? defineSourceText("Looking up…")
      : defineSourceText("Name unavailable"));
  const href = path?.url ?? url;
  return (
    <span className="flex min-w-0 items-center gap-2">
      <Icon className="size-4 shrink-0 text-muted-foreground" />
      <span className="flex min-w-0 flex-wrap items-center gap-x-1">
        {(path?.path ?? []).map((part, index) => (
          <span
            key={index}
            className="flex min-w-0 items-center gap-x-1 text-muted-foreground [overflow-wrap:anywhere]"
          >
            {part}
            <IconChevronRight className="size-3 shrink-0" />
          </span>
        ))}
        {href ? (
          <a
            className="group inline-flex min-w-0 items-center gap-1 font-medium [overflow-wrap:anywhere] hover:underline"
            href={href}
            target="_blank"
            rel="noreferrer"
          >
            {name}
            <IconExternalLink
              aria-hidden
              className="size-3.5 shrink-0 text-muted-foreground group-hover:text-foreground"
            />
          </a>
        ) : (
          <span className="min-w-0 font-medium [overflow-wrap:anywhere]">{name}</span>
        )}
      </span>
    </span>
  );
}

/** A folder path as an ingest override stores it ("Clients/2024"). */
export function FolderPathItem({ path }: { path: string }) {
  const parts = path.split("/").filter(Boolean);
  return (
    <span className="flex min-w-0 items-center gap-2">
      <IconFolder className="size-4 shrink-0 text-muted-foreground" />
      <span className="flex min-w-0 flex-wrap items-center gap-x-1">
        {parts.map((part, index) => (
          <span key={index} className="flex items-center gap-x-1">
            <span
              className={
                index === parts.length - 1
                  ? "font-medium"
                  : "text-muted-foreground"
              }
            >
              {part}
            </span>
            {index < parts.length - 1 && (
              <IconChevronRight className="size-3 shrink-0 text-muted-foreground" />
            )}
          </span>
        ))}
      </span>
    </span>
  );
}
