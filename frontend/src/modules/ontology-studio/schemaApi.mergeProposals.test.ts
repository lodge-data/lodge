import { afterEach, expect, it } from "vitest";
import { setApiFetchTransport } from "@/api/client";
import { loadMergeProposals } from "./schemaApi";

afterEach(() => setApiFetchTransport(null));

const proposal = {
  property_name: "state",
  values: [
    { value: "WI", count: 2 },
    { value: "wi", count: 1 },
  ],
  suggested_canonical: "WI",
  reason: "case_variants",
};

it("returns ready proposals", async () => {
  setApiFetchTransport(async () => Response.json([proposal]));
  await expect(loadMergeProposals("project")).resolves.toEqual({
    proposals: [proposal],
    pending: false,
  });
});

it("reports proposals still being computed instead of failing", async () => {
  setApiFetchTransport(async () =>
    Response.json(
      { detail: "Merge suggestions are still being computed." },
      { status: 503, headers: { "Retry-After": "15" } },
    ),
  );
  await expect(loadMergeProposals("project")).resolves.toEqual({
    proposals: [],
    pending: true,
  });
});

it("still surfaces every other failure", async () => {
  setApiFetchTransport(async () =>
    Response.json({ detail: "Forbidden" }, { status: 403 }),
  );
  await expect(loadMergeProposals("project")).rejects.toMatchObject({
    status: 403,
  });
});
