export interface ForceGraphNode {
  id?: string | number;
  x?: number;
  y?: number;
  fx?: number;
  fy?: number;
  val?: number;
  color?: string;
  label?: string;
  entity_type?: string;
  lod_rank?: number;
}

export interface ForceGraphLink {
  source?: string | number | { id?: string | number; entity_type?: string };
  target?: string | number | { id?: string | number; entity_type?: string };
}
