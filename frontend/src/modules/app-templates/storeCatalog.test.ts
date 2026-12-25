import { describe, expect, it } from "vitest";

import type { AppTemplate } from "./api";
import { categoriesIn, featuredTemplates, filterTemplates } from "./storeCatalog";

function template(overrides: Partial<AppTemplate>): AppTemplate {
  return {
    id: "t",
    project_id: "tp",
    name: "Template",
    description: null,
    visibility: "organization",
    category: null,
    organization_name: null,
    published_at: "2026-11-01T00:00:00Z",
    version: 1,
    entity_types: [],
    relationship_types: [],
    contents: {
      operation_types: [],
      rules: [],
      pipelines: [],
      agent_tasks: [],
      functions: [],
      connectors: [],
    },
    screenshots: [],
    ...overrides,
  };
}

const crm = template({
  id: "crm",
  name: "Pipeline CRM",
  description: "Deals and follow-ups",
  visibility: "everyone",
  category: "sales",
  organization_name: "Lodge",
});
const orders = template({
  id: "orders",
  name: "Work orders",
  category: "operations",
  organization_name: "Acme Shops",
});
const notes = template({ id: "notes", name: "Notes" });

describe("filterTemplates", () => {
  it("keeps every template, in order, with no search or category", () => {
    expect(filterTemplates([crm, orders, notes], "  ", null)).toEqual([
      crm,
      orders,
      notes,
    ]);
  });

  it("needs every word, in any case, across name, description and publisher", () => {
    expect(filterTemplates([crm, orders], "DEALS lodge", null)).toEqual([crm]);
    expect(filterTemplates([crm, orders], "acme", null)).toEqual([orders]);
    expect(filterTemplates([crm, orders], "deals acme", null)).toEqual([]);
  });

  it("narrows to one category, leaving out templates filed under none", () => {
    expect(filterTemplates([crm, orders, notes], "", "operations")).toEqual([
      orders,
    ]);
  });
});

describe("categoriesIn", () => {
  it("lists only the categories in use, in store order", () => {
    expect(categoriesIn([orders, notes, crm])).toEqual([
      "sales",
      "operations",
    ]);
  });
});

describe("featuredTemplates", () => {
  it("features the templates published for everyone", () => {
    expect(featuredTemplates([orders, crm, notes])).toEqual([crm]);
  });

  it("features everything installable when none is published for everyone", () => {
    expect(featuredTemplates([orders, notes])).toEqual([orders, notes]);
  });
});
