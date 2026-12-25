import { describe, expect, it } from "vitest";

import {
  _fromApiFiltersForTests as fromApi,
  _toApiFiltersForTests as toApi,
} from "../src/modules/search/savedSearches";
import { EMPTY_FILTERS } from "../src/modules/search/searchFilters";
import type { SearchFilters } from "../src/modules/search/searchFilters";

describe("saved-search filter round-trip", () => {
  it("fromApi(null) returns empty filters", () => {
    expect(fromApi(null)).toEqual(EMPTY_FILTERS);
  });

  it("fromApi tolerates partial payloads via per-field defaults", () => {
    expect(fromApi({ tags: ["pii"] })).toEqual({
      ...EMPTY_FILTERS,
      tags: ["pii"],
    });
  });

  it("toApi maps camelCase → snake_case", () => {
    const f: SearchFilters = {
      kinds: ["document"],
      projectIds: ["00000000-0000-0000-0000-000000000001"],
      ownerIds: ["00000000-0000-0000-0000-000000000002"],
      tags: ["pii"],
      glossaryTerms: ["term-1"],
      qualityStatuses: [],
      includeArchived: true,
    };
    expect(toApi(f)).toEqual({
      kinds: ["document"],
      project_ids: ["00000000-0000-0000-0000-000000000001"],
      owner_ids: ["00000000-0000-0000-0000-000000000002"],
      tags: ["pii"],
      glossary_terms: ["term-1"],
      quality_statuses: [],
      include_archived: true,
    });
  });

  it("round-trip preserves every field — schema-drift regression", () => {
    const f: SearchFilters = {
      kinds: ["datatable", "document"],
      projectIds: ["00000000-0000-0000-0000-000000000001"],
      ownerIds: ["00000000-0000-0000-0000-000000000002"],
      tags: ["pii", "phi"],
      glossaryTerms: ["dictionary"],
      qualityStatuses: [],
      includeArchived: true,
    };
    expect(fromApi(toApi(f))).toEqual(f);
  });

  it("fromApi rejects non-string array fields rather than crashing", () => {
    // Defensive: a server schema regression that ships a list of
    // numbers (or nested objects) on a string-only field must not
    // crash the menu — every field falls back to empty.
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const garbage = { tags: [1, 2, 3] } as any;
    expect(fromApi(garbage)).toEqual(EMPTY_FILTERS);
  });
});
