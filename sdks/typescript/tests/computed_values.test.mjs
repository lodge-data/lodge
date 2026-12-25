import assert from "node:assert/strict";
import test from "node:test";

import { createClient } from "../dist/index.js";

const PROJECT = "11111111-1111-4111-8111-111111111111";
const ENTITY = "33333333-3333-4333-8333-333333333333";
const INPUT = "44444444-4444-4444-8444-444444444444";

const response = {
  entity_id: ENTITY,
  stale_count: 1,
  values: [
    {
      property_name: "boundary_noise_dba",
      computed_at: "2026-07-14T10:00:00+00:00",
      producer: {
        kind: "operation_run",
        run_id: "55555555-5555-4555-8555-555555555555",
        node_key: null,
        source_kind: "ontology_operation",
        source_id: "55555555-5555-4555-8555-555555555555",
      },
      inputs_recorded: true,
      input_count: 2,
      stale: true,
      changed_inputs: [
        {
          entity_id: INPUT,
          entity_name: "Condition 11",
          entity_type: "permit_condition",
          change: "properties_changed",
          properties: ["limit_dba"],
          restricted_property_count: 1,
          changed_at: "2026-08-02T09:00:00+00:00",
        },
        {
          entity_id: null,
          entity_name: null,
          entity_type: null,
          change: "unavailable",
          properties: [],
          restricted_property_count: 0,
          changed_at: null,
        },
      ],
      rerun: {
        kind: "operation_run",
        operation_type_id: "66666666-6666-4666-8666-666666666666",
        operation_type_name: "model_boundary_noise",
        operation_type_label: "Model boundary noise",
        target_entity_id: ENTITY,
        parameters: { scenario: "august" },
      },
    },
    {
      property_name: "risk_score",
      computed_at: null,
      producer: {
        kind: "pipeline_run",
        run_id: "77777777-7777-4777-8777-777777777777",
        node_key: "write_score",
        source_kind: "workflow_automation",
        source_id: "88888888-8888-4888-8888-888888888888",
      },
      inputs_recorded: false,
      input_count: 0,
      stale: false,
      changed_inputs: [],
      rerun: {
        kind: "pipeline_run",
        definition_id: "88888888-8888-4888-8888-888888888888",
        node_key: "write_score",
      },
    },
  ],
};

test("getEntityComputedValues reports stale values, changed inputs and re-runs", async () => {
  const requests = [];
  const client = createClient({
    baseUrl: "https://lodge.example",
    apiKey: "exk_test",
    fetch: async (url) => {
      requests.push(url);
      return new Response(JSON.stringify(response), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });

  const result = await client
    .ontology(PROJECT)
    .getEntityComputedValues(ENTITY, { propertyName: "boundary_noise_dba" });

  const url = new URL(requests[0]);
  assert.equal(url.pathname, `/api/ontology/entities/${ENTITY}/computed-values`);
  assert.equal(url.searchParams.get("project_id"), PROJECT);
  assert.equal(url.searchParams.get("property_name"), "boundary_noise_dba");
  assert.equal(result.staleCount, 1);
  const [noise, score] = result.values;
  assert.equal(noise.stale, true);
  assert.deepEqual(noise.changedInputs, [
    {
      entityId: INPUT,
      entityName: "Condition 11",
      entityType: "permit_condition",
      change: "properties_changed",
      properties: ["limit_dba"],
      restrictedPropertyCount: 1,
      changedAt: "2026-08-02T09:00:00+00:00",
    },
    {
      entityId: null,
      entityName: null,
      entityType: null,
      change: "unavailable",
      properties: [],
      restrictedPropertyCount: 0,
      changedAt: null,
    },
  ]);
  assert.deepEqual(noise.rerun, {
    kind: "operation_run",
    operationTypeId: "66666666-6666-4666-8666-666666666666",
    operationTypeName: "model_boundary_noise",
    operationTypeLabel: "Model boundary noise",
    targetEntityId: ENTITY,
    parameters: { scenario: "august" },
  });
  assert.equal(score.inputsRecorded, false);
  assert.equal(score.producer.nodeKey, "write_score");
  assert.deepEqual(score.rerun, {
    kind: "pipeline_run",
    definitionId: "88888888-8888-4888-8888-888888888888",
    nodeKey: "write_score",
  });
});

test("getEntityComputedValues rejects an invalid entity id and unknown options", async () => {
  const client = createClient({
    baseUrl: "https://lodge.example",
    apiKey: "exk_test",
    fetch: async () => {
      throw new Error("no request expected");
    },
  });
  const ontology = client.ontology(PROJECT);
  await assert.rejects(() => ontology.getEntityComputedValues("not-a-uuid"));
  await assert.rejects(() =>
    ontology.getEntityComputedValues(ENTITY, { property: "x" }),
  );
});
