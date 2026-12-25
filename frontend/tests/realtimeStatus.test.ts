import { describe, expect, it } from "vitest";
import { realtimeUiState } from "../src/modules/realtime/status";

describe("realtimeUiState", () => {
  it("shows saved when the realtime document is connected and synced", () => {
    expect(
      realtimeUiState({ status: "connected", synced: true }),
    ).toMatchObject({
      label: "saved",
      tone: "success",
      connected: true,
      blocked: false,
    });
  });

  it("shows unsaved ahead of saved when local changes are dirty", () => {
    expect(
      realtimeUiState({
        status: "connected",
        synced: true,
        saveStatus: "dirty",
      }),
    ).toMatchObject({
      label: "unsaved",
      tone: "warning",
      connected: true,
    });
  });

  it("keeps a reconnecting state after an established session drops", () => {
    expect(
      realtimeUiState({
        status: "disconnected",
        hasConnected: true,
      }),
    ).toMatchObject({
      label: "reconnecting",
      tone: "warning",
      blocked: false,
    });
  });

  it("shows offline before reconnecting when the browser is offline", () => {
    expect(
      realtimeUiState({
        status: "disconnected",
        hasConnected: true,
        isOnline: false,
      }),
    ).toMatchObject({
      label: "offline",
      tone: "warning",
      blocked: false,
    });
  });

  it("shows blocked when the realtime hook reports a terminal error", () => {
    expect(
      realtimeUiState({
        status: "disconnected",
        error: "Realtime authentication failed",
        hasConnected: true,
      }),
    ).toMatchObject({
      label: "realtime blocked",
      tone: "danger",
      blocked: true,
    });
  });
});
