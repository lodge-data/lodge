import { defineSourceText } from "@/lib/i18n";
export interface OntologySnapshot {
  id: string;
  project_id: string;
  label: string | null;
  entity_type_count: number;
  relationship_type_count: number;
  captured_at: string;
  captured_by: string | null;
}

export interface OntologySnapshotDetail extends OntologySnapshot {
  snapshot: {
    entity_types?: SnapshotEntityType[];
    relationship_types?: SnapshotRelationshipType[];
  };
}

export interface SnapshotEntityType {
  id?: string;
  name?: string;
  display_name?: string;
  description?: string | null;
  properties?: Array<Record<string, unknown>>;
  deprecated_at?: string | null;
}

export interface SnapshotRelationshipType {
  id?: string;
  name?: string;
  display_name?: string;
  description?: string | null;
  from_entity_type?: string;
  to_entity_type?: string;
  cardinality?: string;
  properties?: Array<Record<string, unknown>>;
  deprecated_at?: string | null;
}

export function snapshotTitle(item: OntologySnapshot): string {
  return item.label?.trim() || defineSourceText("Snapshot {value0}", { value0: item.id.slice(0, 8) });
}
