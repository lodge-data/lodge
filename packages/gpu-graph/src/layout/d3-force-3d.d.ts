// The subset of d3-force-3d the layout drives. d3-force-3d ships no types.
declare module "d3-force-3d" {
  export interface SimulationNode {
    index: number;
    x: number;
    y: number;
    vx: number;
    vy: number;
  }

  export interface Force {
    (alpha: number): void;
    initialize?: (
      nodes: SimulationNode[],
      random: () => number,
      dimensions: number,
    ) => void;
  }

  export interface ManyBodyForce extends Force {
    distanceMax(distance: number): ManyBodyForce;
    theta(theta: number): ManyBodyForce;
  }

  export interface Simulation {
    force(name: string, force: Force): Simulation;
    stop(): Simulation;
    alpha(alpha: number): Simulation;
    alphaDecay(decay: number): Simulation;
    alphaMin(min: number): Simulation;
    tick(iterations?: number): Simulation;
  }

  export function forceSimulation(
    nodes: SimulationNode[],
    dimensions: number,
  ): Simulation;
  export function forceManyBody(): ManyBodyForce;
  export function forceCenter(): Force;
}
