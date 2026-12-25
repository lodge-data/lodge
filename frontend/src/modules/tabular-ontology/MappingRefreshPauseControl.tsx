import { useState } from "react";
import { IconLoader2 } from "@tabler/icons-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { defineSourceText, useI18n } from "@/lib/i18n";

import type { TabularOntologyMapping } from "./api";
import {
  isAutomaticRefreshPaused,
  setTabularMappingAutomaticRefreshPaused,
} from "./refreshPause";

export function MappingRefreshPauseControl({
  mapping,
  disabled,
  onReload,
  onError,
}: {
  mapping: TabularOntologyMapping;
  disabled: boolean;
  onReload: () => Promise<void>;
  onError: (message: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const [saving, setSaving] = useState(false);
  if (mapping.status !== "active") return null;
  const paused = isAutomaticRefreshPaused(mapping);

  const toggle = async () => {
    setSaving(true);
    try {
      await setTabularMappingAutomaticRefreshPaused(mapping.id, !paused);
      toast.success(
        paused
          ? i18nT("Automatic runs resumed for {name}", { name: mapping.name })
          : i18nT("Automatic runs paused for {name}", { name: mapping.name }),
      );
      await onReload();
    } catch (err) {
      onError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to change automatic runs"),
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="xs"
          onClick={() => void toggle()}
          disabled={disabled || saving}
          data-testid="mapping-refresh-pause-toggle"
        >
          {saving ? <IconLoader2 className="h-3.5 w-3.5 animate-spin" /> : null}
          {paused
            ? i18nT("Resume automatic runs")
            : i18nT("Pause automatic runs")}
        </Button>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs">
        {paused
          ? i18nT(
              "Let source syncs and scheduled refreshes run this mapping again.",
            )
          : i18nT(
              "Stop source syncs and scheduled refreshes from re-running this mapping and cancel its waiting automatic runs. Materialize now still works.",
            )}
      </TooltipContent>
    </Tooltip>
  );
}
