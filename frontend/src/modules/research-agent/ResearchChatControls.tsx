import {
  IconEraser,
  IconMessageCircle,
  IconMessageCircleMinus,
  IconLayoutSidebarRightExpand,
} from "@tabler/icons-react";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface ResearchChatControlsProps {
  centered: boolean;
  disabled: boolean;
  tabsOpen: boolean;
  pickerOpen: boolean;
  hasConversation: boolean;
  hasMessages: boolean;
  onClear: () => void;
  onOpenPicker: () => void;
  onClose: () => void;
}

export function ResearchChatControls({
  centered,
  disabled,
  tabsOpen,
  pickerOpen,
  hasConversation,
  hasMessages,
  onClear,
  onOpenPicker,
  onClose,
}: ResearchChatControlsProps) {
  const { t: i18nT } = useI18n();
  return (
    <div
      className={`mb-2 flex items-center gap-1.5 ${centered ? "mx-auto w-full max-w-3xl" : ""}`}
    >
      <div className="flex-1" />
      <LightweightTooltip label={defineSourceText("Clear chat context")}>
        <button
          type="button"
          onClick={onClear}
          disabled={disabled || (!hasConversation && !hasMessages)}
          className="rounded p-1 text-muted-foreground hover:bg-surface-hover hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40"
          aria-label={i18nT("Clear chat context")}
        >
          <IconEraser size={16} />
        </button>
      </LightweightTooltip>
      <LightweightTooltip label={defineSourceText("Close agent panel")}>
        <button
          type="button"
          onClick={onClose}
          className="rounded p-1 text-muted-foreground hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          aria-label={i18nT("Close agent panel")}
        >
          <IconMessageCircleMinus size={16} aria-hidden />
        </button>
      </LightweightTooltip>
      {!tabsOpen && !pickerOpen && (
        <LightweightTooltip label={defineSourceText("Open workspace pane")}>
          <button
            type="button"
            onClick={onOpenPicker}
            className="rounded p-1 text-muted-foreground hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            aria-label={i18nT("Open workspace pane")}
          >
            <IconLayoutSidebarRightExpand size={16} aria-hidden />
          </button>
        </LightweightTooltip>
      )}
    </div>
  );
}

export function ShowChatButton({ onClick }: { onClick: () => void }) {
  const { t } = useI18n();
  return <LightweightTooltip label={defineSourceText("Show the agent chat panel")}>
    <button type="button" onClick={onClick} aria-label={t("Show the agent chat panel")} data-tour="open-agent-chat"
      className="rounded p-1 text-muted-foreground hover:bg-surface-hover focus-visible:ring-2 focus-visible:ring-ring">
      <IconMessageCircle size={16} aria-hidden />
    </button>
  </LightweightTooltip>;
}
