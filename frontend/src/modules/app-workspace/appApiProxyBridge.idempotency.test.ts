import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/api/client";

import { dispatchAppApiRpc } from "./appApiProxyBridge";

vi.mock("@/api/client", () => ({
  apiFetch: vi.fn(),
  apiFetchArrayBuffer: vi.fn(),
}));

const fetchMock = vi.mocked(apiFetch);
const signal = new AbortController().signal;
const ENTITY = "a0000147-0000-4000-8000-000000000147";

/** An app's idempotency key reaches run creation, and nothing else. */
describe("app api proxy bridge idempotency keys", () => {
  beforeEach(() => {
    fetchMock.mockReset();
  });

  it("forwards an idempotency key on run creation as the Idempotency-Key header", async () => {
    fetchMock.mockResolvedValueOnce({ id: ENTITY, status: "succeeded" });
    const body = { operation_type_id: ENTITY, target_entity_id: ENTITY };

    await dispatchAppApiRpc(
      "project-1",
      {
        method: "POST",
        path: "/ontology/operation-runs",
        query: {},
        body,
        idempotencyKey: "visit-1",
      },
      signal,
    );

    expect(fetchMock).toHaveBeenCalledWith(
      "/ontology/operation-runs?project_id=project-1",
      expect.objectContaining({
        method: "POST",
        headers: expect.objectContaining({ "Idempotency-Key": "visit-1" }),
      }),
    );
  });

  it("refuses an idempotency key that is malformed or off run creation", async () => {
    const create = {
      method: "POST",
      path: "/ontology/operation-runs",
      query: {},
      body: {},
    };
    for (const idempotencyKey of ["", "has space", "x".repeat(201), 7]) {
      await expect(
        dispatchAppApiRpc("project-1", { ...create, idempotencyKey }, signal),
      ).rejects.toThrow("api idempotencyKey must be");
    }
    await expect(
      dispatchAppApiRpc(
        "project-1",
        {
          method: "POST",
          path: "/ontology/entities/batch",
          query: {},
          body: { entity_ids: [ENTITY] },
          idempotencyKey: "k-1",
        },
        signal,
      ),
    ).rejects.toThrow("only on operation run creation");
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
