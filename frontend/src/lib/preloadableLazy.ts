import {
  createElement,
  lazy,
  useState,
  type ComponentType,
  type FunctionComponent,
} from "react";

export interface PreloadableComponent<
  TProps = object,
> extends FunctionComponent<TProps> {
  /** Starts (once) the module download; resolves when it can render. */
  preload: () => Promise<unknown>;
  /** Whether a new mount renders without suspending. */
  isLoaded: () => boolean;
}

/** A component loaded on demand. Before its module has loaded it renders
 *  through ``lazy`` (suspending to the nearest boundary). Once loaded, by
 *  ``preload`` or an earlier render, new mounts render it directly, so a
 *  preloaded surface paints in its first commit instead of a fallback. */
export function preloadableLazy<TProps extends object>(
  load: () => Promise<ComponentType<TProps>>,
  displayName: string,
): PreloadableComponent<TProps> {
  let loaded: ComponentType<TProps> | null = null;
  let pending: Promise<ComponentType<TProps>> | null = null;
  const preload = () => {
    if (pending) return pending;
    const download = load().then((component) => {
      loaded = component;
      return component;
    });
    pending = download;
    // A failed download may be retried by a later preload.
    download.catch(() => {
      if (pending === download) pending = null;
    });
    return download;
  };
  const Lazy = lazy(async () => ({ default: await preload() }));
  function Preloadable(props: TProps) {
    // Fixed per mount: switching from the lazy wrapper to the loaded component
    // would remount the surface and drop its state.
    const [Loaded] = useState(() => loaded);
    return createElement(Loaded ?? Lazy, props as never);
  }
  Preloadable.displayName = `Lazy(${displayName})`;
  return Object.assign(Preloadable, {
    preload,
    isLoaded: () => loaded !== null,
  });
}
