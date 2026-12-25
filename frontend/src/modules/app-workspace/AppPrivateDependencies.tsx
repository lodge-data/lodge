import { useState } from "react";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import { useConfirm } from "@/providers/ConfirmProvider";
import { libraryApi, resolveLibraryFolder, type MovePreview } from "@/modules/library/api";
import {
  confirmedLibraryChange,
  type MyFilesChoice,
} from "@/modules/library/confirmLibraryChange";
import { LibraryMyFilesMoveDialog } from "@/modules/library/LibraryMyFilesMoveDialog";
import type { AppPrivateDependency } from "./types";

interface Crossing {
  preview: MovePreview;
  answer: (choice: MyFilesChoice | null) => void;
}

/**
 * Problems rows for assets the app reads that only its author can open. Without
 * them everyone else sees a bare "Table not found" and nobody can tell why.
 */
export function AppPrivateDependencies({
  projectId,
  dependencies,
  onMoved,
}: {
  projectId: string;
  dependencies: AppPrivateDependency[];
  onMoved: () => void;
}) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [crossing, setCrossing] = useState<Crossing | null>(null);
  const [moving, setMoving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const confirmMyFiles = (preview: MovePreview) =>
    new Promise<MyFilesChoice | null>((resolve) =>
      setCrossing({
        preview,
        answer: (choice) => {
          setCrossing(null);
          resolve(choice);
        },
      }),
    );

  const moveToProject = async () => {
    setMoving(true);
    setError(null);
    try {
      const root = await resolveLibraryFolder(projectId, "root");
      const items = dependencies.map((item) => ({
        type: item.asset_kind,
        id: item.asset_id,
      }));
      const moved = await confirmedLibraryChange(
        (token, keepSharing) =>
          libraryApi.move(projectId, items, root, token, keepSharing),
        confirm,
        confirmMyFiles,
      );
      if (moved) onMoved();
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : i18nT("Could not move these items out of My files."),
      );
    } finally {
      setMoving(false);
    }
  };

  return (
    <>
      {dependencies.map((item) => (
        <div
          key={`${item.asset_kind}:${item.asset_id}`}
          className="whitespace-pre-wrap text-amber-600 dark:text-amber-400"
        >
          {i18nT(
            "“{name}” is in your My files, so only you can open it. Everyone else who opens this app gets a not-found error where it reads it.",
            { name: item.name ?? item.asset_id },
          )}
        </div>
      ))}
      <div className="flex items-center gap-2 py-1">
        <Button
          size="sm"
          variant="outline"
          disabled={moving}
          onClick={() => void moveToProject()}
        >
          {dependencies.length === 1
            ? i18nT("Move to project library")
            : i18nT("Move {count} items to project library", {
                count: dependencies.length,
              })}
        </Button>
        {error ? <span className="text-destructive">{error}</span> : null}
      </div>
      {crossing ? (
        <LibraryMyFilesMoveDialog
          preview={crossing.preview}
          onAnswer={crossing.answer}
        />
      ) : null}
    </>
  );
}
