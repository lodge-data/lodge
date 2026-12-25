/**
 * Shared modal chrome for every pipeline step and start condition. One
 * centered dialog with a fixed header, a scrolling body, and a footer that
 * never wraps, so every step type opens the same way.
 *
 *   <Inspector open={...} onOpenChange={...}>
 *     <InspectorHeader>
 *       <InspectorTitle>...</InspectorTitle>
 *       <InspectorSubtitle>...</InspectorSubtitle>
 *     </InspectorHeader>
 *     <InspectorBody>...</InspectorBody>
 *     <StepModalFooter ... />
 *   </Inspector>
 */

import * as React from "react";
import { IconCheck, IconCopy } from "@tabler/icons-react";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Disclosure, JsonBlock } from "@/components/ui/disclosure";
import { formatDateTime, formatRelativeAge } from "@/lib/format";
import { cn } from "@/lib/utils";

import { statusPillClasses } from "../pipelineRunUi";
import { FooterSavesProvider } from "./inspectorFooterSaves";
import { defineSourceText, useI18n } from "@/lib/i18n";

export interface InspectorProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** "form" fits short single-purpose forms such as a start condition. */
  size?: "step" | "form";
  children: React.ReactNode;
}

export function Inspector({
  open,
  onOpenChange,
  size = "step",
  children,
}: InspectorProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className={cn(
          "grid max-h-[calc(100vh-4rem)] grid-rows-[auto_minmax(0,1fr)_auto] gap-0 overflow-hidden p-0",
          size === "step"
            ? "h-[min(820px,calc(100vh-4rem))] w-[min(880px,calc(100vw-2rem))] sm:max-w-[880px]"
            : "w-[min(560px,calc(100vw-2rem))] sm:max-w-[560px]",
        )}
      >
        <FooterSavesProvider>{children}</FooterSavesProvider>
      </DialogContent>
    </Dialog>
  );
}

export function InspectorHeader({ children }: { children: React.ReactNode }) {
  return (
    <DialogHeader className="border-b py-3.5 pl-5 pr-14 text-left">
      <div className="flex min-w-0 items-center gap-3">{children}</div>
    </DialogHeader>
  );
}

export function InspectorTitle({ children }: { children: React.ReactNode }) {
  return (
    <DialogTitle className="truncate text-base leading-snug">
      {children}
    </DialogTitle>
  );
}

export function InspectorSubtitle({ children }: { children: React.ReactNode }) {
  return (
    <DialogDescription className="mt-0.5 truncate text-xs text-muted-foreground">
      {children}
    </DialogDescription>
  );
}

export function InspectorBody({
  children,
  className,
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "min-h-0 overflow-y-auto px-6 py-5 text-sm space-y-6",
        className,
      )}
    >
      {children}
    </div>
  );
}

export function InspectorFooter({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex items-center justify-end gap-2 border-t bg-muted/20 px-5 py-3">
      {children}
    </div>
  );
}

export function InspectorSectionLabel({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <h3 className="text-sm font-semibold text-foreground">
      {children}
    </h3>
  );
}

export function InspectorKV({
  rows,
}: {
  rows: Array<[string, React.ReactNode]>;
}) {
  return (
    <dl className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.5fr)] gap-x-3 gap-y-1.5 text-meta">
      {rows.map(([k, v]) => (
        <React.Fragment key={k}>
          <dt className="min-w-0 [overflow-wrap:anywhere] text-muted-foreground">{k}</dt>
          <dd className="min-w-0 [overflow-wrap:anywhere] text-foreground">{v}</dd>
        </React.Fragment>
      ))}
    </dl>
  );
}

export function InspectorSection({
  label,
  children,
  className,
}: {
  label?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <section className={cn("space-y-2.5", className)}>
      {label !== undefined && (
        <InspectorSectionLabel>{label}</InspectorSectionLabel>
      )}
      {children}
    </section>
  );
}

export function InspectorFact({
  label,
  value,
  hint,
}: {
  label: React.ReactNode;
  value: React.ReactNode;
  hint?: React.ReactNode;
}) {
  return (
    <div className="grid grid-cols-[minmax(0,180px)_minmax(0,1fr)] items-baseline gap-3 text-meta">
      <div className="text-muted-foreground">{label}</div>
      <div className="text-foreground">
        <div>{value}</div>
        {hint && (
          <div className="text-caption text-muted-foreground mt-0.5">{hint}</div>
        )}
      </div>
    </div>
  );
}

export function InspectorHashChip({
  value,
  display,
}: {
  value: string;
  display?: string;
}) {
  const [copied, setCopied] = React.useState(false);
  const short = display ?? `${value.slice(0, 8)}…${value.slice(-4)}`;
  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard can be blocked (insecure context, permissions). Fall
      // back silently — the value is still visible in the tooltip.
    }
  };
  return (
    <button
      type="button"
      onClick={handleCopy}
      title={value}
      className={cn(
        "inline-flex items-center gap-1 rounded border border-border/60 bg-muted/30 px-1.5 py-0.5",
        "font-mono text-caption text-muted-foreground hover:bg-muted hover:text-foreground",
      )}
    >
      {short}
      {copied ? (
        <IconCheck className="h-3 w-3" />
      ) : (
        <IconCopy className="h-3 w-3 opacity-60" />
      )}
    </button>
  );
}

export const InspectorDisclosure = Disclosure;
export const InspectorJsonBlock = JsonBlock;

export function InspectorStatusPill({
  status,
}: {
  status: string | null | undefined;
}) {
  const label = status ?? defineSourceText("unknown");
  return (
    <span
      className={cn(
        "rounded-full px-2 py-0.5 text-caption font-medium",
        statusPillClasses(status),
      )}
    >
      {label}
    </span>
  );
}

export function InspectorRelativeTime({
  iso,
}: {
  iso: string | null | undefined;
}) {
  const { t: i18nT } = useI18n();
  if (!iso)
    return <span className="text-muted-foreground">{i18nT("Never")}</span>;
  return (
    <span title={iso}>
      {formatRelativeAge(iso)}{" "}
      <span className="text-muted-foreground">· {formatDateTime(iso)}</span>
    </span>
  );
}
