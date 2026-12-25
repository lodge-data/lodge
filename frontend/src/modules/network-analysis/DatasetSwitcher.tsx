/**
 * Which dataset the `/network` page is currently showing.
 *
 * Distinct from `NetworkSource` in ./types.ts — that type describes
 * what the agent/workspace consumes (entities vs mapping, with
 * publication nested as `kind: "publication"` on a mapping variant).
 * This one is the UI-side pick for the dashboard dropdown, where
 * publications are a top-level option.
 */
/**
 * ``publication.source_kind`` discriminates the underlying snapshot
 * shape so the pane can route mapping-sourced publications to the
 * mapping viewer and entity-graph publications to the ontology
 * snapshot viewer. Optional because workspace state persisted before
 * the discriminator was plumbed through has no value; the pane router
 * resolves it lazily from the API in that case.
 */
export type PublicationSourceKind = "mapping" | "entities";

/**
 * Which coordinate space a pane renders in.
 *
 * ``relational`` is the force-layout projection, ``geographic`` is the
 * geodetic map projection, and ``spatial`` is a local metric 3D world.
 *
 * Geography is only defined for the ontology projection: placement
 * comes from ``entity_type_definitions.geo_binding`` ->
 * ``entity_geo_positions``, which mapping projections and published
 * snapshots have no rows in. So ``view`` lives on the ontology
 * variant only rather than being a field every source carries and
 * two thirds of them have to ignore.
 */
export type NetworkViewMode = "relational" | "geographic" | "spatial";

export type NetworkSourceSelection =
  | { kind: "ontology"; view?: NetworkViewMode }
  | { kind: "mapping"; id: string; name: string }
  | {
      kind: "publication";
      id: string;
      name: string;
      source_kind?: PublicationSourceKind;
    };
