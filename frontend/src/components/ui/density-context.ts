import { createContext, useContext } from "react";

/**
 * How much room the shared primitives take. Full pages (Library, Home,
 * admin) are comfortable. Workspaces inside split panes are compact, as the
 * workbench rules in AGENTS.md require.
 */
export type Density = "compact" | "comfortable";

export const DensityContext = createContext<Density>("comfortable");

/** The density for a primitive: its own prop wins over the provider. */
export function useDensity(override?: Density): Density {
  const inherited = useContext(DensityContext);
  return override ?? inherited;
}

/** Height of one list row, shared by rows and their loading skeletons. */
export const ROW_HEIGHT: Record<Density, string> = {
  compact: "h-8",
  comfortable: "h-12",
};
