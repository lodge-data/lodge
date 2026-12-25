import { useState } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";

import type { CreateDestination } from "./createDestination";
import { folderPathLabel } from "./libraryFormat";
import { LibraryFolderPicker } from "./LibraryFolderPicker";

/** The shared "Location" row every create flow shows, with a Change button. */
export function CreateDestinationField({
  projectId,
  destination,
  label,
  sharedOnly = false,
  disabled = false,
}: {
  projectId: string;
  destination: CreateDestination;
  label?: string;
  sharedOnly?: boolean;
  disabled?: boolean;
}) {
  const { t: i18nT } = useI18n();
  const [picking, setPicking] = useState(false);
  const { folder, setFolder, error } = destination;
  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-xs font-medium text-foreground">
        {label ?? i18nT("Location")}
      </span>
      <div className="flex min-w-0 items-center gap-2 rounded-md border px-2 py-1">
        <span
          className="min-w-0 flex-1 break-words text-xs"
          data-testid="create-destination-path"
          aria-live="polite"
        >
          {folder
            ? folderPathLabel(folder.path)
            : error
              ? i18nT("Could not load folders")
              : i18nT("Loading folders")}
        </span>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => setPicking(true)}
          disabled={disabled || !folder}
        >
          {i18nT("Change")}
        </Button>
      </div>
      {error ? (
        <p role="alert" className="text-xs text-destructive">
          {error}
        </p>
      ) : null}
      {picking && folder ? (
        <LibraryFolderPicker
          projectId={projectId}
          title={label ?? i18nT("Location")}
          initialFolder={folder.is_root ? "root" : folder.id}
          sharedOnly={sharedOnly}
          onChoose={async (chosen) => {
            await setFolder(chosen);
          }}
          onClose={() => setPicking(false)}
        />
      ) : null}
    </div>
  );
}
