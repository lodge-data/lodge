import assert from "node:assert/strict";
import test from "node:test";

import { notAppliedOf } from "../dist/index.js";

const kept = {
  entity_id: "invoice-1",
  property: "amount",
  value: 12500,
  reason: "hand_edit",
  message: "'amount' was not changed.",
};

test("notAppliedOf lists the values a finished run did not apply", () => {
  const run = { id: "run-1", status: "succeeded", result: { not_applied: [kept] } };

  assert.deepEqual(notAppliedOf(run), [kept]);
});

test("notAppliedOf is empty when a run applied everything or its result is withheld", () => {
  assert.deepEqual(notAppliedOf({ id: "run-1", status: "succeeded", result: {} }), []);
  assert.deepEqual(notAppliedOf({ id: "run-2", status: "succeeded", result: null }), []);
});
