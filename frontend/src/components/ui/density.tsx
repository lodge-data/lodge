import type { ReactNode } from "react";
import { DensityContext, type Density } from "./density-context";

/** Sets the density for every shared primitive inside it. */
export function DensityProvider({
  density,
  children,
}: {
  density: Density;
  children: ReactNode;
}) {
  return (
    <DensityContext.Provider value={density}>
      {children}
    </DensityContext.Provider>
  );
}
