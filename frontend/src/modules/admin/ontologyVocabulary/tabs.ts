// The vocabulary shell that owned the tab definitions is gone (the
// Ontology Studio workspace absorbed it); this module keeps only the
// shared types its former bodies still exchange.

export interface MigrationRenameTarget {
  kind: "entity-type" | "relationship-type";
  name: string;
}
