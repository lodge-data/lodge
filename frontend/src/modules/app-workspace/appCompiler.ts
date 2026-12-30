import { defineSourceText } from "@/lib/i18n";
import { downloadForBuild } from "./appCompilerDownloads";
import * as esbuild from "esbuild-wasm";
import wasmUrl from "esbuild-wasm/esbuild.wasm?url";
import {
  APP_SDK_MODULE_SOURCE,
  APP_SDK_SHARED_MODULES,
} from "./appSdkModule";
import {
  APP_NETWORK_I18N_MODULE_SOURCE,
  APP_NETWORK_MODULE_SOURCE,
} from "./appNetworkModule";
import { compileAppTailwind } from "./appTailwind";
import { RemoteFetchLimiter, readBoundedRemoteText } from "./appCompilerRemote";
export { RemoteFetchLimiter, readBoundedRemoteText } from "./appCompilerRemote";
import { APP_VIDEO_MODULE_SOURCE } from "./appVideoModule";
import { APP_LAYOUT_MODULE_SOURCE } from "./appLayoutModule";
import {
  esmShUrl,
  assertEsmShUrl,
  assertSelfContainedOutput,
  describeAllowedStaticAssetOrigins,
  isAllowedStaticAssetUrl,
  isStaticSubresourceKind,
  normalizeSourcePath,
  resolveEntryPoint,
  resolveRelativeSource,
  sourceLoader,
  RemoteModuleBudget,
} from "./appCompilerModel";
import type { AppCompileResult } from "./types";

/**
 * Lodge's first-party component modules, served to the bundler by specifier.
 * Each is TSX source compiled into the app, under its own namespace so its
 * relative and host imports can be resolved separately from app source.
 */
const LODGE_COMPONENT_MODULES: Readonly<
  Record<string, { namespace: string; source: string }>
> = {
  "@lodge/network": { namespace: "lodge-network", source: APP_NETWORK_MODULE_SOURCE },
  "@lodge/maps": {
    namespace: "lodge-maps",
    source: `
      import React, { forwardRef } from "react";
      import { EmbeddedNetworkPane } from "@lodge/network";

      export const Map = forwardRef(function Map(
        { basemap, camera, mode = "points", filters, settings, ...props }, ref
      ) {
        const name = basemap ?? (props.theme === "dark" ? "carbon" : "canvas");
        if (!["carbon", "canvas", "atlas"].includes(name)) {
          throw new Error("Choose carbon, canvas or atlas.");
        }
        const graph = {
          ...settings, source: undefined, kind: "ontology", view: "geographic",
          geo_basemap_style: "lodge:" + name, geo_camera: camera,
          geo_map_mode: mode, filters,
        };
        return <EmbeddedNetworkPane title="Lodge map" {...props} ref={ref}
          theme={props.theme ?? (name === "carbon" ? "dark" : "light")}
          initialView={{ graphs: [graph] }} lockView />;
      });
    `,
  },
  "@lodge/video": { namespace: "lodge-video", source: APP_VIDEO_MODULE_SOURCE },
  "@lodge/layout": { namespace: "lodge-layout", source: APP_LAYOUT_MODULE_SOURCE },
};

let initializePromise: Promise<void> | null = null;
const ESM_SH_ORIGIN = "https://esm.sh";
const MAX_REMOTE_MODULES = 160;
const MAX_REMOTE_BYTES = 10 * 1024 * 1024;
const REMOTE_TIMEOUT_MS = 12_000;
const MAX_CACHE_ENTRIES = 320;
const MAX_CACHE_BYTES = 20 * 1024 * 1024;
const MAX_OUTPUT_BYTES = 20 * 1024 * 1024;
const MAX_CONCURRENT_REMOTE_FETCHES = 6;
const remoteSourceCache = new Map<
  string,
  { contents: string; contentType: string; bytes: number }
>();
let remoteSourceCacheBytes = 0;

function ensureInitialized(): Promise<void> {
  initializePromise ??= (
    typeof window === "undefined"
      ? esbuild.initialize({})
      : downloadForBuild("the app compiler", () =>
          esbuild.initialize({ wasmURL: wasmUrl, worker: true }),
        )
  ).catch((error: unknown) => {
    // Kept, one failed download would fail every later build in this tab.
    initializePromise = null;
    throw error;
  });
  return initializePromise;
}

function messageText(message: esbuild.Message): string {
  const location = message.location;
  return location
    ? `${location.file}:${location.line}:${location.column}: ${message.text}`
    : message.text;
}

export async function compileAppSource(
  sourceFiles: Record<string, string>,
  dependencies: Record<string, string>,
): Promise<AppCompileResult> {
  const files = Object.fromEntries(
    Object.entries(sourceFiles).map(([path, source]) => [
      normalizeSourcePath(path),
      source,
    ]),
  );
  const entryPoint = resolveEntryPoint(files);
  const [, utilityCss] = await Promise.all([
    ensureInitialized(),
    compileAppTailwind(files),
  ]);
  const remoteBudget = new RemoteModuleBudget(
    MAX_REMOTE_MODULES,
    MAX_REMOTE_BYTES,
  );
  const remoteFetchLimiter = new RemoteFetchLimiter(
    MAX_CONCURRENT_REMOTE_FETCHES,
  );
  const remoteControllers = new Set<AbortController>();
  let remoteFailure: Error | null = null;

  const stopRemoteFetches = (error: unknown): Error => {
    const failure = error instanceof Error ? error : new Error(String(error));
    remoteFailure ??= failure;
    for (const controller of remoteControllers) controller.abort();
    return remoteFailure;
  };

  const checkedRemoteUrl = (value: string, base?: string): string => {
    return assertEsmShUrl(value, base);
  };

  const loadRemoteModule = async (url: string) => {
    const cached = remoteSourceCache.get(url);
    let loaded = cached;
    if (!loaded) {
      loaded = await remoteFetchLimiter.run(async () => {
        if (remoteFailure) throw remoteFailure;
        const controller = new AbortController();
        remoteControllers.add(controller);
        const timeout = globalThis.setTimeout(
          () => controller.abort(),
          REMOTE_TIMEOUT_MS,
        );
        try {
          const response = await downloadForBuild(url, () =>
            fetch(url, {
              mode: "cors",
              credentials: "omit",
              redirect: "follow",
              signal: controller.signal,
            }),
          );
          const finalUrl = checkedRemoteUrl(response.url);
          if (finalUrl !== response.url) {
            throw new Error(
              defineSourceText("Dependency redirect was not accepted: {value0}", { value0: response.url }),
            );
          }
          if (!response.ok) {
            throw new Error(
              defineSourceText("Dependency fetch failed ({value0}): {value1}", { value0: response.status, value1: url }),
            );
          }
          const declaredBytes = Number(response.headers.get("content-length"));
          if (
            Number.isFinite(declaredBytes) &&
            declaredBytes > MAX_REMOTE_BYTES
          ) {
            throw new Error(
              defineSourceText("Dependency module declares {value0} bytes: {value1}", { value0: declaredBytes, value1: url }),
            );
          }
          const body = await readBoundedRemoteText({
            response,
            url,
            maxModuleBytes: MAX_REMOTE_BYTES,
            budget: remoteBudget,
          });
          const nextLoaded = {
            contents: body.contents,
            contentType: response.headers.get("content-type") ?? "",
            bytes: body.bytes,
          };
          const loadedBytes = body.bytes;
          while (
            remoteSourceCache.size >= MAX_CACHE_ENTRIES ||
            remoteSourceCacheBytes + loadedBytes > MAX_CACHE_BYTES
          ) {
            const oldest = remoteSourceCache.entries().next().value as
              | [
                  string,
                  { contents: string; contentType: string; bytes: number },
                ]
              | undefined;
            if (!oldest) break;
            remoteSourceCache.delete(oldest[0]);
            remoteSourceCacheBytes -= oldest[1].bytes;
          }
          remoteSourceCache.set(url, nextLoaded);
          remoteSourceCacheBytes += loadedBytes;
          return nextLoaded;
        } catch (error) {
          throw stopRemoteFetches(error);
        } finally {
          globalThis.clearTimeout(timeout);
          remoteControllers.delete(controller);
        }
      });
    } else {
      remoteBudget.add(url, loaded.bytes);
    }
    return loaded;
  };

  const result = await esbuild.build({
    entryPoints: [entryPoint],
    bundle: true,
    format: "esm",
    platform: "browser",
    target: ["es2022"],
    jsx: "automatic",
    write: false,
    outdir: "/out",
    entryNames: "app",
    sourcemap: "inline",
    splitting: false,
    metafile: true,
    plugins: [
      {
        name: "lodge-app-virtual-files",
        setup(build) {
          build.onResolve({ filter: /.*/ }, (args) => {
            if (args.kind !== "entry-point") return null;
            const path = normalizeSourcePath(args.path);
            return Object.hasOwn(files, path)
              ? { path, namespace: "app-source" }
              : { errors: [{ text: defineSourceText("Entry file not found: {value0}", { value0: args.path }) }] };
          });
          // `@lodge/sdk` and the shared modules it re-exports. The
          // sub-path specifiers are the published package's own, so app
          // source that imports them keeps working after it moves out.
          build.onResolve({ filter: /^@lodge\/sdk(\/[a-z-]+)?$/ }, (args) =>
            args.path === "@lodge/sdk" || Object.hasOwn(APP_SDK_SHARED_MODULES, args.path)
              ? { path: args.path, namespace: "lodge-sdk" }
              : null,
          );
          // A shared module's relative import (`./ontology_summary.js`) names
          // its sibling by file; the sibling is served under its sub-path.
          build.onResolve(
            { filter: /^\.\/[a-z_]+\.js$/, namespace: "lodge-sdk" },
            (args) => {
              const module = `@lodge/sdk/${args.path.slice(2, -3).replaceAll("_", "-")}`;
              return Object.hasOwn(APP_SDK_SHARED_MODULES, module)
                ? { path: module, namespace: "lodge-sdk" }
                : null;
            },
          );
          build.onLoad({ filter: /.*/, namespace: "lodge-sdk" }, (args) => {
            const contents =
              args.path === "@lodge/sdk"
                ? APP_SDK_MODULE_SOURCE
                : APP_SDK_SHARED_MODULES[args.path];
            if (contents === undefined) {
              throw new Error(
                defineSourceText("Unknown Lodge SDK module: {value0}", { value0: args.path }),
              );
            }
            return { contents, loader: "ts" as const };
          });
          // Registered before the component modules' bare-import resolver:
          // esbuild asks resolvers in registration order.
          build.onResolve(
            { filter: /^@\/lib\/i18n$/, namespace: "lodge-network" },
            () => ({
              path: "@lodge/network-i18n",
              namespace: "lodge-network-i18n",
            }),
          );
          build.onLoad(
            { filter: /.*/, namespace: "lodge-network-i18n" },
            () => ({
              contents: APP_NETWORK_I18N_MODULE_SOURCE,
              loader: "js",
            }),
          );
          for (const [specifier, { namespace, source }] of Object.entries(
            LODGE_COMPONENT_MODULES,
          )) {
            build.onResolve(
              { filter: new RegExp(`^${specifier.replace("/", "\\/")}$`) },
              () => ({ path: specifier, namespace }),
            );
            build.onLoad({ filter: /.*/, namespace }, () => ({
              contents: source,
              loader: "tsx",
            }));
            // These modules import React and other packages exactly as app
            // source does, pinned to the app's own versions.
            build.onResolve({ filter: /^[^./]/, namespace }, (args) => {
              try {
                return {
                  path: checkedRemoteUrl(esmShUrl(args.path, dependencies)),
                  namespace: "remote-source",
                };
              } catch (error) {
                return { errors: [{ text: String(error) }] };
              }
            });
          }
          build.onResolve({ filter: /^https?:\/\// }, (args) => {
            // A stylesheet's @import or url() is a subresource the browser
            // fetches and renders, never code this bundle runs. Leaving an
            // allowlisted one external is what makes a webfont load at all --
            // bundling it would defeat the point.
            if (
              isStaticSubresourceKind(args.kind) &&
              isAllowedStaticAssetUrl(args.path)
            ) {
              return { path: args.path, external: true };
            }
            if (args.namespace !== "remote-source") {
              return {
                errors: [
                  {
                    text:
                      defineSourceText("Direct remote imports are not allowed. Declare a package in ") +
                      defineSourceText("package.json to import it, or reference a stylesheet asset ") +
                      defineSourceText("from {value0}.", { value0: describeAllowedStaticAssetOrigins() }),
                  },
                ],
              };
            }
            try {
              return {
                path: checkedRemoteUrl(args.path),
                namespace: "remote-source",
              };
            } catch (error) {
              return { errors: [{ text: String(error) }] };
            }
          });
          build.onResolve(
            { filter: /^\//, namespace: "remote-source" },
            (args) => {
              try {
                return {
                  path: checkedRemoteUrl(args.path, ESM_SH_ORIGIN),
                  namespace: "remote-source",
                };
              } catch (error) {
                return { errors: [{ text: String(error) }] };
              }
            },
          );
          build.onResolve(
            { filter: /^\.?\.?\//, namespace: "remote-source" },
            (args) => {
              try {
                return {
                  path: checkedRemoteUrl(args.path, args.importer),
                  namespace: "remote-source",
                };
              } catch (error) {
                return { errors: [{ text: String(error) }] };
              }
            },
          );
          build.onResolve(
            { filter: /^[^./]/, namespace: "app-source" },
            (args) => {
              try {
                return {
                  path: checkedRemoteUrl(esmShUrl(args.path, dependencies)),
                  namespace: "remote-source",
                };
              } catch (error) {
                return { errors: [{ text: String(error) }] };
              }
            },
          );
          build.onResolve(
            { filter: /^[^./]/, namespace: "remote-source" },
            (args) => {
              try {
                return {
                  path: checkedRemoteUrl(esmShUrl(args.path, dependencies)),
                  namespace: "remote-source",
                };
              } catch (error) {
                return { errors: [{ text: String(error) }] };
              }
            },
          );
          build.onResolve({ filter: /^\.?\.?\// }, (args) => {
            const resolved = resolveRelativeSource(
              args.importer,
              args.path,
              files,
            );
            return resolved
              ? { path: resolved, namespace: "app-source" }
              : {
                  errors: [
                    {
                      text: defineSourceText("Cannot resolve {value0} from {value1}", { value0: args.path, value1: args.importer }),
                    },
                  ],
                };
          });
          build.onResolve({ filter: /.*/ }, (args) => {
            const path = normalizeSourcePath(args.path);
            if (Object.hasOwn(files, path))
              return { path, namespace: "app-source" };
            return null;
          });
          build.onLoad({ filter: /.*/, namespace: "app-source" }, (args) => ({
            contents: files[args.path],
            loader: sourceLoader(args.path),
          }));
          build.onLoad(
            { filter: /.*/, namespace: "remote-source" },
            async (args) => {
              try {
                const loaded = await loadRemoteModule(args.path);
                return {
                  contents: loaded.contents,
                  loader: loaded.contentType.includes("text/css")
                    ? "css"
                    : sourceLoader(new URL(args.path).pathname),
                };
              } catch (error) {
                return {
                  errors: [
                    {
                      text:
                        error instanceof Error ? error.message : String(error),
                    },
                  ],
                };
              }
            },
          );
        },
      },
    ],
  });
  const javascript = result.outputFiles.find((file) =>
    file.path.endsWith(".js"),
  );
  const css = result.outputFiles.find((file) => file.path.endsWith(".css"));
  if (!javascript) throw new Error(defineSourceText("The app build did not produce JavaScript."));
  const externalImports = Object.entries(result.metafile.outputs).flatMap(
    ([output, meta]) =>
      meta.imports
        .filter((item) => item.external)
        .map((item) => ({ output, path: item.path })),
  );
  assertSelfContainedOutput(javascript.text, externalImports);
  const compiledCss = `${utilityCss}\n${css?.text ?? ""}`;
  const outputBytes = new TextEncoder().encode(
    `${javascript.text}${compiledCss}`,
  ).byteLength;
  if (outputBytes > MAX_OUTPUT_BYTES) {
    throw new Error(
      defineSourceText("App output is {value0} bytes; the preview limit is {value1} bytes.", { value0: outputBytes, value1: MAX_OUTPUT_BYTES }),
    );
  }
  return {
    javascript: javascript.text,
    css: compiledCss,
    warnings: result.warnings.map(messageText),
  };
}
