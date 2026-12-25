import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.fn();
vi.mock("@/api/client", () => ({ apiFetch: (...args: unknown[]) => apiFetch(...args) }));

import {
  ENTITY_DETAIL_SHARE_MS,
  forgetEntityDetailReads,
  readEntityDetail,
  readEntitySummary,
} from "./entityDetailReads";

const ENTITY = "22222222-2222-2222-2222-222222222222";
const PROJECT = "11111111-1111-1111-1111-111111111111";

describe("readEntityDetail", () => {
  beforeEach(() => {
    apiFetch.mockReset();
    forgetEntityDetailReads();
  });
  afterEach(() => {forgetEntityDetailReads();vi.useRealTimers();});

  it("answers two readers of one entity, within a gesture, with one request", async () => {
    apiFetch.mockResolvedValue({ properties: {} });
    const first = readEntityDetail(ENTITY, PROJECT, { relationshipLimit: 4 }, 1_000);
    const second = readEntityDetail(ENTITY, PROJECT, { relationshipLimit: 4 }, 1_000 + 900);
    expect(second).toBe(first);
    await first;
    expect(apiFetch).toHaveBeenCalledTimes(1);
  });

  it("asks again once the completed answer's sharing window has passed", async () => {
    vi.useFakeTimers();vi.setSystemTime(1_000);
    apiFetch.mockResolvedValue({ properties: {} });
    await readEntityDetail(ENTITY, PROJECT, { relationshipLimit: 4 });
    await vi.advanceTimersByTimeAsync(ENTITY_DETAIL_SHARE_MS);
    await readEntityDetail(ENTITY, PROJECT, { relationshipLimit: 4 });
    expect(apiFetch).toHaveBeenCalledTimes(2);
  });

  it("keeps a different window a different request", () => {
    apiFetch.mockResolvedValue({ properties: {} });
    readEntityDetail(ENTITY, PROJECT, { relationshipLimit: 4 }, 1_000);
    readEntityDetail(ENTITY, PROJECT, { relationshipLimit: 32 }, 1_000);
    expect(apiFetch).toHaveBeenCalledTimes(2);
  });

  it("forgets a failed read so the next ask is a real retry", async () => {
    apiFetch.mockRejectedValueOnce(new Error("503"));
    await expect(
      readEntityDetail(ENTITY, PROJECT, { relationshipLimit: 4 }, 1_000),
    ).rejects.toThrow("503");
    apiFetch.mockResolvedValue({ properties: {} });
    await readEntityDetail(ENTITY, PROJECT, { relationshipLimit: 4 }, 1_000 + 10);
    expect(apiFetch).toHaveBeenCalledTimes(2);
  });

  it("reads a summary without the relationship window or the gated degree", async () => {
    apiFetch.mockResolvedValue({ properties: {} });
    await readEntitySummary(ENTITY, PROJECT, 1_000);
    expect(apiFetch).toHaveBeenCalledWith(
      `/network/entity/${ENTITY}?project_id=${PROJECT}&relationship_limit=4` +
        "&include_relationships=false&include_metrics=false",
    );
  });

  it("shares one summary between the card and the route reader of a click", () => {
    apiFetch.mockResolvedValue({ properties: {} });
    const card = readEntitySummary(ENTITY, PROJECT, 1_000);
    const route = readEntitySummary(ENTITY, PROJECT, 1_000 + 50);
    expect(route).toBe(card);
    expect(apiFetch).toHaveBeenCalledTimes(1);
  });

  it("keeps the summary and the full read distinct requests", () => {
    apiFetch.mockResolvedValue({ properties: {} });
    readEntitySummary(ENTITY, PROJECT, 1_000);
    readEntityDetail(ENTITY, PROJECT, { relationshipLimit: 4 }, 1_000);
    expect(apiFetch).toHaveBeenCalledTimes(2);
  });
});
