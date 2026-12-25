import { useEffect, useState } from "react";
import { defineSourceText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export type RealtimeConnectionStatus =
  | "idle"
  | "connecting"
  | "connected"
  | "disconnected";

export type RealtimeSaveStatus = "saved" | "dirty" | "saving" | "error";

export type RealtimeUiTone = "neutral" | "success" | "warning" | "danger";

export interface RealtimeUiState {
  label: LocalizedText;
  tone: RealtimeUiTone;
  connected: boolean;
  blocked: boolean;
}

export function useBrowserOnline(): boolean {
  const [online, setOnline] = useState(() => browserOnline());

  useEffect(() => {
    const updateOnline = () => setOnline(browserOnline());
    window.addEventListener("online", updateOnline);
    window.addEventListener("offline", updateOnline);
    return () => {
      window.removeEventListener("online", updateOnline);
      window.removeEventListener("offline", updateOnline);
    };
  }, []);

  return online;
}

export function browserOnline(): boolean {
  if (typeof navigator === "undefined") return true;
  return navigator.onLine !== false;
}

export function realtimeUiState({
  status,
  synced = false,
  error = null,
  isOnline = true,
  hasConnected = false,
  saveStatus = "saved",
}: {
  status: RealtimeConnectionStatus;
  synced?: boolean;
  error?: string | null;
  isOnline?: boolean;
  hasConnected?: boolean;
  saveStatus?: RealtimeSaveStatus;
}): RealtimeUiState {
  if (!isOnline) {
    return {
      label: defineSourceText("offline"),
      tone: "warning",
      connected: false,
      blocked: false,
    };
  }
  if (error) {
    return {
      label: defineSourceText("realtime blocked"),
      tone: "danger",
      connected: false,
      blocked: true,
    };
  }
  if (status === "connected") {
    if (saveStatus === "saving") {
      return {
        label: defineSourceText("saving"),
        tone: "neutral",
        connected: true,
        blocked: false,
      };
    }
    if (saveStatus === "dirty") {
      return {
        label: defineSourceText("unsaved"),
        tone: "warning",
        connected: true,
        blocked: false,
      };
    }
    if (saveStatus === "error") {
      return {
        label: defineSourceText("save failed"),
        tone: "danger",
        connected: true,
        blocked: true,
      };
    }
    return {
      label: synced ? defineSourceText("saved") : defineSourceText("syncing"),
      tone: synced ? "success" : "neutral",
      connected: true,
      blocked: false,
    };
  }
  if (hasConnected && (status === "connecting" || status === "disconnected")) {
    return {
      label: defineSourceText("reconnecting"),
      tone: "warning",
      connected: false,
      blocked: false,
    };
  }
  if (status === "connecting") {
    return {
      label: defineSourceText("connecting"),
      tone: "neutral",
      connected: false,
      blocked: false,
    };
  }
  return {
    label:
      status === "idle"
        ? defineSourceText("idle")
        : defineSourceText("disconnected"),
    tone: "neutral",
    connected: false,
    blocked: false,
  };
}
