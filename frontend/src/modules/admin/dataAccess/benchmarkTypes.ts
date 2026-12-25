import type { Predicate } from "./api";
export interface BenchmarkDefinition {
  sources: { kind: string; id: string; properties: string[] }[];
  metric: {
    operation: "avg" | "sum" | "count" | "min" | "max";
    property: string | null;
  };
  protectedunit: { property: string; namespace: "project" };
  cohort: { unit_ids: (string | number | boolean)[]; conditions: Predicate[] };
  group_by: string[];
  allowedfilters: string[];
  resultaudience: {
    scopes: { dimension_id: string; acceptable_keys: string[] }[];
    markings: string[];
  };
  refreshschedule: string | null;
  privacy: {
    min_distinct_units: number;
    max_contributions_per_unit: number;
    value_bounds: [number, number] | null;
    max_dominance: number;
    complementary_suppression: true;
    disclosurepolicy: string;
    min_changed_units: number;
    require_disjoint_cells: true;
  };
}
export interface SavedBenchmark {
  id: string;
  name: string;
  enabled: boolean;
  current_version: number;
  definition: BenchmarkDefinition;
  approved_by: string | null;
  approved_at: string | null;
  revoked_at: string | null;
}
export const newBenchmark = (policy: string): BenchmarkDefinition => ({
  sources: [],
  metric: { operation: "avg", property: "" },
  protectedunit: { property: "", namespace: "project" },
  cohort: { unit_ids: [], conditions: [] },
  group_by: [],
  allowedfilters: [],
  resultaudience: { scopes: [], markings: [] },
  refreshschedule: null,
  privacy: {
    min_distinct_units: 10,
    max_contributions_per_unit: 1,
    value_bounds: [0, 1000],
    max_dominance: 0.2,
    complementary_suppression: true,
    disclosurepolicy: policy,
    min_changed_units: 10,
    require_disjoint_cells: true,
  },
});
