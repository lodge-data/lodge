// Types of GET /ontology/catalog.
export type CatalogEntityType = {
  id: string;
  name: string;
  displayName: string;
  description: string | null;
  stratum: string;
  parentType: string | null;
  deprecated: boolean;
  properties: Record<string, unknown>[];
  /** Live entities of the type the caller can read; null when the project's data is not readable. */
  entityCount: number | null;
};
export type CatalogRelationshipType = {
  id: string;
  name: string;
  displayName: string;
  description: string | null;
  fromEntityType: string;
  toEntityType: string;
  cardinality: string;
  deprecated: boolean;
  properties: Record<string, unknown>[];
};
export type CatalogProject = {
  projectId: string;
  projectName: string;
  entityTypes: CatalogEntityType[];
  relationshipTypes: CatalogRelationshipType[];
};
export type OntologyCatalog = { projects: CatalogProject[] };
