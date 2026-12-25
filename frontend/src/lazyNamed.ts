import type { ComponentType } from "react";
import {
  preloadableLazy,
  type PreloadableComponent,
} from "@/lib/preloadableLazy";

type ComponentModule<TName extends string> = Record<
  TName,
  ComponentType<object>
>;

/** A route component loaded on demand; see ``preloadableLazy``. */
export function lazyNamed<TName extends string>(
  load: () => Promise<ComponentModule<TName>>,
  exportName: TName,
): PreloadableComponent {
  return preloadableLazy(async () => (await load())[exportName], exportName);
}
