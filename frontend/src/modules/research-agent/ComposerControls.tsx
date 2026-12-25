import { useEffect, useRef, useState } from "react";

import type { AgentModelOption, PermissionMode } from "./useAgentRunSettings";
import { PERMISSION_MODES } from "./useAgentRunSettings";
import { modelGroups } from "./modelGroups";
import { AI_SETTINGS_PATH } from "@/api/aiNotConfigured";
import { defineSourceText, useI18n } from "@/lib/i18n";

/**
 * Composer footer: how the agent behaves this run, and which model runs
 * it.
 *
 * Sits under the input rather than in the chat header because these are
 * properties of the message you are about to send, and you decide them
 * while looking at what you typed. The header is for properties of the
 * conversation.
 */

interface ComposerControlsProps {
  permissionMode: PermissionMode;
  onPermissionModeChange: (next: PermissionMode) => void;
  models: AgentModelOption[];
  modelId: string | null;
  modelLabel: string;
  onModelChange: (next: string | null) => void;
  disabled?: boolean;
  onModelPickerOpen?: () => void;
  leading?: React.ReactNode;
  trailing?: React.ReactNode;
}

export function ComposerControls({
  permissionMode,
  onPermissionModeChange,
  models,
  modelId,
  modelLabel,
  onModelChange,
  disabled = false,
  onModelPickerOpen,
  leading,
  trailing,
}: ComposerControlsProps) {
  const { t: i18nT } = useI18n();
  const active = PERMISSION_MODES.find((m) => m.value === permissionMode);
  const split = Boolean(leading || trailing);
  return (
    <div
      className={
        split
          ? "flex items-center justify-between gap-2 px-2 pb-2 pt-1 text-caption"
          : "flex items-center gap-1.5 px-0.5 pt-1.5 text-caption"
      }
    >
      <div className="flex min-w-0 items-center gap-1">
        {leading}
        <Picker
          label={i18nT(active?.label ?? "Approve")}
          title={active ? i18nT(active.description) : undefined}
          disabled={disabled}
          // Plan is a materially narrower run, so it reads as a state
          // rather than a default; auto is the one with no safety net.
          tone={
            permissionMode === "auto"
              ? "text-amber-600 dark:text-amber-400"
              : permissionMode === "plan"
                ? "text-primary"
                : "text-muted-foreground"
          }
        >
          {(close) =>
            PERMISSION_MODES.map((mode) => (
              <MenuItem
                key={mode.value}
                selected={mode.value === permissionMode}
                onSelect={() => {
                  onPermissionModeChange(mode.value);
                  close();
                }}
                title={i18nT(mode.label)}
                subtitle={i18nT(mode.description)}
              />
            ))
          }
        </Picker>
      </div>

      <div className="flex min-w-0 items-center gap-1.5">
        <Picker
          label={modelLabel}
          disabled={disabled}
          onOpen={onModelPickerOpen}
          align={split ? "right" : "left"}
        >
          {(close) => {
            const groups = modelGroups(models);
            const item = (model: AgentModelOption) => (
              <MenuItem
                key={`${model.provider}:${model.model_id}`}
                selected={`${model.provider}:${model.model_id}` === modelId}
                onSelect={() => {
                  onModelChange(`${model.provider}:${model.model_id}`);
                  close();
                }}
                title={model.display_name}
                subtitle={defineSourceText("{value0}{value1}", {
                  value0: model.provider,
                  value1: model.supports_vision
                    ? defineSourceText(" · vision")
                    : "",
                })}
              />
            );
            return (
              <>
                <MenuItem
                  selected={modelId === null}
                  onSelect={() => {
                    onModelChange(null);
                    close();
                  }}
                  title={i18nT("Default")}
                  subtitle={
                    groups.defaultModel
                      ? groups.defaultModel.display_name
                      : i18nT("The model this organization runs on")
                  }
                />
                {groups.restricted ? (
                  <>
                    {groups.included.length > 0 ? (
                      <>
                        <MenuHeading>
                          {i18nT("Included with Lodge credits")}
                        </MenuHeading>
                        {groups.included.map(item)}
                      </>
                    ) : null}
                    {groups.ownKey.length > 0 ? (
                      <>
                        <MenuHeading>{i18nT("On your own keys")}</MenuHeading>
                        {groups.ownKey.map(item)}
                      </>
                    ) : null}
                    {groups.unavailable > 0 ? (
                      <p className="border-t border-border/60 px-2 pb-1 pt-2 text-caption text-muted-foreground">
                        {groups.included.length + groups.ownKey.length > 0
                          ? i18nT(
                              "{value0} more models run only on your own provider key.",
                              { value0: groups.unavailable },
                            )
                          : i18nT(
                              "Every model here runs on your own provider key.",
                            )}{" "}
                        <a
                          href={AI_SETTINGS_PATH}
                          className="font-medium text-foreground underline-offset-2 hover:underline"
                        >
                          {i18nT("Connect a key in AI settings")}
                        </a>
                      </p>
                    ) : null}
                  </>
                ) : (
                  groups.included.map(item)
                )}
              </>
            );
          }}
        </Picker>
        {trailing}
      </div>
    </div>
  );
}

function Picker({
  label,
  title,
  tone = "text-muted-foreground",
  disabled,
  children,
  onOpen,
  align = "left",
}: {
  label: string;
  title?: string;
  tone?: string;
  disabled?: boolean;
  children: (close: () => void) => React.ReactNode;
  onOpen?: () => void;
  align?: "left" | "right";
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  // Close on any outside click. Without this a picker left open swallows
  // the next click the operator meant for the composer.
  useEffect(() => {
    if (!open) return;
    const onDown = (event: MouseEvent) => {
      if (!ref.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={ref} className="relative min-w-0">
      <button
        type="button"
        disabled={disabled}
        title={title}
        onClick={() => {
          if (!open) onOpen?.();
          setOpen((v) => !v);
        }}
        className={`flex max-w-full items-center gap-1 rounded-md px-1.5 py-1 hover:bg-surface-hover disabled:opacity-50 ${tone}`}
      >
        <span className="max-w-[160px] truncate">{label}</span>
        <span aria-hidden className="text-[9px] opacity-70">
          ▾
        </span>
      </button>
      {open && (
        // Bounded and scrollable. The model list is the whole available
        // registry -- several hundred entries once OpenRouter is configured --
        // and the menu opens UPWARD from the composer, so an uncapped list ran
        // off the top of the screen with its first entries unreachable.
        // ``overscroll-contain`` keeps a scroll that reaches the end of the
        // list from continuing into the conversation behind it.
        <div className={`absolute bottom-full ${align === "right" ? "right-0" : "left-0"} z-30 mb-1.5 max-h-[min(24rem,60vh)] w-72 overflow-y-auto overscroll-contain rounded-xl border border-border/60 bg-popover p-1.5 shadow-lg`}>
          {children(() => setOpen(false))}
        </div>
      )}
    </div>
  );
}

function MenuHeading({ children }: { children: React.ReactNode }) {
  return (
    <p className="px-2 pb-1 pt-2.5 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
      {children}
    </p>
  );
}

function MenuItem({
  selected,
  onSelect,
  title,
  subtitle,
}: {
  selected: boolean;
  onSelect: () => void;
  title: string;
  subtitle: string;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={`flex w-full flex-col items-start gap-0.5 rounded px-2 py-1.5 text-left hover:bg-surface-hover ${
        selected ? "bg-accent/60" : ""
      }`}
    >
      <span className="text-xs font-medium text-foreground">{title}</span>
      <span className="text-caption text-muted-foreground">{subtitle}</span>
    </button>
  );
}
