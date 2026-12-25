import assert from "node:assert/strict";
import test from "node:test";

import { createClient } from "../dist/index.js";

const PROJECT = "11111111-1111-4111-8111-111111111111";
const OTHER = "22222222-2222-4222-8222-222222222222";

test("getOntologyCatalog lists the types of every readable project", async () => {
  const requests = [];
  const client = createClient({
    baseUrl: "https://lodge.example",
    apiKey: "exk_test",
    fetch: async (url, init) => {
      requests.push({ url, init });
      return new Response(
        JSON.stringify({
          projects: [
            {
              project_id: OTHER,
              project_name: "Sports",
              entity_types: [
                {
                  id: "t1",
                  name: "athlete",
                  display_name: "Athlete",
                  description: null,
                  stratum: "world",
                  parent_type: null,
                  deprecated: false,
                  properties: [{ name: "label", type: "string" }],
                  entity_count: 2,
                },
              ],
              relationship_types: [
                {
                  id: "r1",
                  name: "plays_for",
                  display_name: "Plays for",
                  description: null,
                  from_entity_type: "athlete",
                  to_entity_type: "team",
                  cardinality: "many_to_one",
                  deprecated: false,
                  properties: [],
                },
              ],
            },
          ],
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    },
  });

  const catalog = await client.ontology(PROJECT).getOntologyCatalog();

  assert.equal(requests[0].url, "https://lodge.example/api/ontology/catalog");
  assert.equal(catalog.projects[0].projectId, OTHER);
  const [athlete] = catalog.projects[0].entityTypes;
  assert.equal(athlete.displayName, "Athlete");
  assert.equal(athlete.entityCount, 2);
  assert.deepEqual(athlete.properties, [{ name: "label", type: "string" }]);
  const [playsFor] = catalog.projects[0].relationshipTypes;
  assert.equal(playsFor.fromEntityType, "athlete");
  assert.equal(playsFor.cardinality, "many_to_one");
});
