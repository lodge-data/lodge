import { IconChecklist, IconRefresh } from "@tabler/icons-react";
import { useRef } from "react";
import { useParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { ApprovalsQueue } from "@/modules/approvals/ApprovalsQueue";
import { useI18n } from "@/lib/i18n";

export function ProjectApprovalsPage() {
  const { t: i18nT } = useI18n();
  const { projectId } = useParams<{ projectId: string }>();
  const refreshRef = useRef<(() => void) | null>(null);

  if (!projectId) return null;

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <header className="flex items-center justify-between gap-4 border-b border-border px-4 py-3 sm:px-6 sm:py-4">
        <div className="flex items-center gap-2">
          <IconChecklist size={20} className="text-muted-foreground" />
          <h1 className="text-lg font-semibold">{i18nT("Approvals")}</h1>
        </div>
        <Button
          size="icon"
          variant="ghost"
          onClick={() => refreshRef.current?.()}
          aria-label={i18nT("Refresh pending approvals")}
        >
          <IconRefresh size={16} />
        </Button>
      </header>
      <div className="flex-1 overflow-y-auto p-4 sm:p-6">
        <ApprovalsQueue projectId={projectId} refreshRef={refreshRef} />
      </div>
    </div>
  );
}
