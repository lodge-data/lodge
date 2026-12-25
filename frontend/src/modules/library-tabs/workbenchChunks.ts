import { matchPath } from "react-router-dom";
import {
  preloadableLazy,
  type PreloadableComponent,
} from "@/lib/preloadableLazy";
import { assetPageRoutes } from "./assetPageRoutes";

/** The workbench's tab set, loaded on demand. */
export const LazyWorkspaceTabSet = preloadableLazy(
  () => import("./WorkspaceTabSet").then((module) => module.WorkspaceTabSet),
  "WorkspaceTabSet",
);

/** The router that renders a page tab, loaded on demand. */
export const LazyAssetPageRouter = preloadableLazy(
  () => import("./AssetPageRouter").then((module) => module.AssetPageRouter),
  "AssetPageRouter",
);

/** Downloads what a page tab needs to paint: its router and its page. */
export function preloadAssetPage(href: string): Promise<unknown> {
  const pathname = new URL(href, window.location.origin).pathname;
  const route = assetPageRoutes.find((candidate) =>
    matchPath(candidate.path, pathname),
  );
  const page = route?.element;
  const component =
    page && typeof page === "object" && "type" in page
      ? (page.type as Partial<PreloadableComponent>)
      : null;
  return Promise.all([LazyAssetPageRouter.preload(), component?.preload?.()]);
}
