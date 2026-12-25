import { useEffect, useState } from "react";
import { IconX } from "@tabler/icons-react";
import { IconAction } from "@/components/ui/icon-action";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { extractErrorMessage } from "@/api/response";
import { useI18n } from "@/lib/i18n";
import { AppDataTypeDetails } from "./AppDataTypeDetails";
import { AppDataTypeMark, LinkEnds } from "./AppDataTypeMark";
import { fetchAppTypeSources, type AppDataType } from "./appData";

export function AppDataTypeDialog({
  type,
  projectId,
  workspaceId,
  onClose,
}: {
  type: AppDataType;
  projectId: string;
  workspaceId: string;
  onClose: () => void;
}) {
  const { t: i18nT, formatNumber } = useI18n();
  const [data, setData] = useState<AppDataType | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    fetchAppTypeSources(workspaceId, type.name, controller.signal)
      .then((report) => {
        if (controller.signal.aborted) return;
        const found = report.projects
          .find((project) => project.project_id === projectId)
          ?.types.find(
            (item) => item.kind === type.kind && item.name === type.name,
          );
        if (found) setData(found);
        else
          setError(
            new Error(i18nT("This type is no longer available to inspect.")),
          );
      })
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) setError(reason ?? new Error());
      });
    return () => controller.abort();
  }, [workspaceId, projectId, type.name, type.kind, attempt, i18nT]);
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent
        showCloseButton={false}
        className="flex max-h-[88dvh] w-[min(96vw,800px)] flex-col gap-0 overflow-hidden p-0 sm:max-w-[800px]"
      >
        <IconAction
          label={i18nT("Close")}
          size="compact"
          className="absolute right-3 top-3"
          onClick={onClose}
        >
          <IconX size={16} aria-hidden />
        </IconAction>
        <DialogHeader className="shrink-0 border-b border-border px-5 py-4 pr-12">
          <div className="flex items-start gap-3">
            <AppDataTypeMark type={type} />
            <div className="min-w-0 space-y-1">
              <DialogTitle className="break-words">
                {type.display_name}
              </DialogTitle>
              <DialogDescription>
                {type.kind === "entity_type"
                  ? i18nT(
                      "A kind of record. {value0} in this project. Below: where they come from and what the app shows of them.",
                      {
                        value0: i18nT("{value0} records", {
                          value0: formatNumber(type.record_count ?? 0),
                        }),
                      },
                    )
                  : i18nT(
                      "A kind of link between records. Below: where these links come from and what the app shows of them.",
                    )}
              </DialogDescription>
              {type.kind === "relationship_type" ? (
                <LinkEnds type={type} />
              ) : null}
              {type.description ? (
                <p className="break-words text-xs text-muted-foreground">
                  {type.description}
                </p>
              ) : null}
            </div>
          </div>
        </DialogHeader>
        <div className="min-h-0 overflow-y-auto px-5 py-4">
          {error ? (
            <div role="alert" className="space-y-2 text-sm text-destructive">
              <p>
                {extractErrorMessage(
                  error,
                  i18nT(
                    "The app's data could not be loaded. Only project admins can see it.",
                  ),
                )}
              </p>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setError(null);
                  setAttempt((value) => value + 1);
                }}
              >
                {i18nT("Retry")}
              </Button>
            </div>
          ) : data ? (
            <AppDataTypeDetails
              type={data}
              projectId={projectId}
              workspaceId={workspaceId}
            />
          ) : (
            <p role="status" className="text-sm text-muted-foreground">
              {i18nT("Loading sources…")}
            </p>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
