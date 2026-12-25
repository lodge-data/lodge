import { useCallback, useState } from "react";
import type { ResearchCapabilities } from "./ResearchViewModel";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

const STORAGE_KEY = "lodge.dismissedResearchCapabilityWarnings";

type CapabilityWarningId = "agent-model";

export interface CapabilityWarning {
  id: CapabilityWarningId;
  message: LocalizedText;
  dismissible: boolean;
}

function loadDismissed(): Set<string> {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed)) {
      return new Set(parsed.filter((v) => typeof v === "string"));
    }
  } catch {
    // Dismissal state is cosmetic; storage errors should not block chat.
  }
  return new Set();
}

function saveDismissed(dismissed: Set<string>): void {
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(Array.from(dismissed)));
  } catch {
    // Ignore storage failures.
  }
}

function dismissKey(
  projectId: string | null | undefined,
  warningId: CapabilityWarningId,
): string {
  return `${projectId ?? "global"}:${warningId}`;
}

function warningFromCapabilities(
  capabilities: ResearchCapabilities | null,
): CapabilityWarning | null {
  if (!capabilities) return null;
  // AI that is simply not connected yet is explained when the person acts:
  // the refused send shows the card that links to AI settings.
  if (capabilities.ai_settings_path) return null;
  if (!capabilities.agent_configured) {
    return {
      id: "agent-model",
      message: defineText(
        "AI agent model is not configured. Pick an active model in Admin before sending a message.",
      ),
      dismissible: false,
    };
  }
  return null;
}

export function useResearchCapabilityWarning(
  capabilities: ResearchCapabilities | null,
  projectId: string | null | undefined,
): {
  warning: CapabilityWarning | null;
  dismissWarning: (() => void) | undefined;
} {
  const [dismissed, setDismissed] = useState<Set<string>>(() =>
    loadDismissed(),
  );
  const warning = warningFromCapabilities(capabilities);
  const key = warning?.dismissible ? dismissKey(projectId, warning.id) : null;
  const visible = warning && (!key || !dismissed.has(key)) ? warning : null;
  const dismissWarning = useCallback(() => {
    if (!key) return;
    setDismissed((previous) => {
      const next = new Set(previous);
      next.add(key);
      saveDismissed(next);
      return next;
    });
  }, [key]);

  return {
    warning: visible,
    dismissWarning: visible?.dismissible ? dismissWarning : undefined,
  };
}
