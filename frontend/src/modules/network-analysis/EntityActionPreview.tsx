import { useEffect, useState } from "react";
import { IconPlayerPlay } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import {
  getEntityOperations,
  type EntityOperationType,
} from "@/modules/operations/entityAttentionApi";
import { courseOfAction } from "./courseOfAction";
import { useI18n } from "@/lib/i18n";

interface EntityActionPreviewProps {
  entityId: string;
  onOpenActions?: () => void;
}

/** Compact, read-only preview of the actions available in the live state. */
export function EntityActionPreview({
  entityId,
  onOpenActions,
}: EntityActionPreviewProps) {
  const { t: i18nT } = useI18n();
  const [result, setResult] = useState<{
    entityId: string;
    operations: EntityOperationType[] | null;
  } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    getEntityOperations(entityId, controller.signal)
      .then((operations) => {
        if (!controller.signal.aborted) setResult({ entityId, operations });
      })
      .catch(() => {
        if (!controller.signal.aborted)
          setResult({ entityId, operations: null });
      });
    return () => controller.abort();
  }, [entityId]);

  const operations = result?.entityId === entityId ? result.operations : null;
  const loading = result?.entityId !== entityId;

  if (!loading && operations?.length === 0) return null;

  return (
    <section className="mt-3 border-t border-border pt-2 text-xs">
      <div className="flex items-center justify-between gap-2">
        <h4 className="text-caption font-semibold text-muted-foreground">
          {i18nT("Available now")}
        </h4>
        <span className="text-caption text-emerald-500">{i18nT("Live")}</span>
      </div>
      {loading ? (
        <p className="mt-1 text-muted-foreground">
          {i18nT("Loading available actions…")}
        </p>
      ) : operations === null ? (
        <p className="mt-1 text-muted-foreground">
          {i18nT("Could not load available actions.")}
        </p>
      ) : (
        <>
          <ul className="mt-1 divide-y divide-border/70 border-y border-border/70">
            {operations.map((operation) => (
              <li key={operation.id} className="py-1.5">
                <span className="font-medium text-foreground">
                  {operation.display_name || operation.name}
                </span>
                {actionObjective(operation) ? (
                  <span className="mt-0.5 block leading-4 text-muted-foreground">
                    {actionObjective(operation)}
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
          {onOpenActions ? (
            <Button
              type="button"
              size="sm"
              className="mt-2 h-7 w-full"
              onClick={onOpenActions}
            >
              <IconPlayerPlay className="size-3.5" />
              {i18nT("Review all actions")}
            </Button>
          ) : null}
        </>
      )}
    </section>
  );
}

function actionObjective(operation: EntityOperationType): string | null {
  const course = courseOfAction(operation);
  if (course?.objective) return course.objective;
  return operation.description || null;
}
