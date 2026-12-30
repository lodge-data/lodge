import { beforeEach, describe, expect, it, vi } from "vitest";

type ResolveCallback = (args: {
  path: string;
  namespace: string;
  importer: string;
  kind: string;
}) => unknown;

const compiler = vi.hoisted(() => ({
  resolveRequest: null as null | {
    path: string;
    namespace: string;
    importer: string;
    kind: string;
  },
  javascript: "export {};",
  outdir: null as string | null,
  resolveResult: null as unknown,
  outputs: null as null | Record<
    string,
    { imports: Array<{ path: string; external: boolean }> }
  >,
}));

vi.mock("esbuild-wasm", () => ({
  initialize: vi.fn().mockResolvedValue(undefined),
  build: vi.fn(
    async (options: {
      outdir?: string;
      plugins: Array<{
        setup(build: {
          onResolve(
            options: { filter: RegExp; namespace?: string },
            callback: ResolveCallback,
          ): void;
          onLoad(): void;
        }): void;
      }>;
    }) => {
      compiler.outdir = options.outdir ?? null;
      const resolvers: Array<{
        filter: RegExp;
        namespace?: string;
        callback: ResolveCallback;
      }> = [];
      options.plugins[0]?.setup({
        onResolve(options, callback) {
          resolvers.push({ ...options, callback });
        },
        onLoad() {},
      });
      if (compiler.resolveRequest) {
        for (const resolver of resolvers) {
          if (
            resolver.namespace &&
            resolver.namespace !== compiler.resolveRequest.namespace
          )
            continue;
          resolver.filter.lastIndex = 0;
          if (!resolver.filter.test(compiler.resolveRequest.path)) continue;
          const result = (await resolver.callback(compiler.resolveRequest)) as {
            errors?: Array<{ text: string }>;
          } | null;
          if (!result) continue;
          compiler.resolveResult = result;
          if (result.errors?.length) throw new Error(result.errors[0]?.text);
          break;
        }
      }
      return {
        outputFiles: [{ path: "/out.js", text: compiler.javascript }],
        metafile: {
          outputs: compiler.outputs ?? { "/out.js": { imports: [] } },
        },
        warnings: [],
      };
    },
  ),
}));

import {
  compileAppSource,
  readBoundedRemoteText,
  RemoteFetchLimiter,
} from "./appCompiler";
import { RemoteModuleBudget } from "./appCompilerModel";

describe("app compiler plugin guards", () => {
  beforeEach(() => {
    compiler.resolveRequest = null;
    compiler.javascript = "export {};";
    compiler.outdir = null;
    compiler.resolveResult = null;
    compiler.outputs = null;
  });

  it("starts the compiler again after a failed start", async () => {
    vi.resetModules();
    const esbuild = await import("esbuild-wasm");
    vi.mocked(esbuild.initialize).mockRejectedValueOnce(new Error("no compiler"));
    const { compileAppSource: compile } = await import("./appCompiler");
    const files = { "src/main.tsx": "export {};" };
    await expect(compile(files, {})).rejects.toThrow("no compiler");
    await expect(compile(files, {})).resolves.toBeTruthy();
  });

  it("configures an output directory so project CSS can be emitted", async () => {
    await compileAppSource(
      {
        "src/main.tsx": 'import "./styles.css";',
        "src/styles.css": "body { color: red; }",
      },
      {},
    );
    expect(compiler.outdir).toBe("/out");
  });

  it("rejects direct URL imports from project source", async () => {
    compiler.resolveRequest = {
      path: "https://esm.sh/react",
      namespace: "app-source",
      importer: "src/main.tsx",
      kind: "import-statement",
    };
    await expect(compileAppSource({ "src/main.tsx": "" }, {})).rejects.toThrow(
      "Direct remote imports are not allowed",
    );
  });

  it("rejects off-origin URLs reached from a remote dependency", async () => {
    compiler.resolveRequest = {
      path: "https://evil.example/payload.js",
      namespace: "remote-source",
      importer: "https://esm.sh/react",
      kind: "import-statement",
    };
    await expect(compileAppSource({ "src/main.tsx": "" }, {})).rejects.toThrow(
      "Remote import is not allowed",
    );
  });

  it("rejects runtime dynamic imports in emitted JavaScript", async () => {
    compiler.javascript = "const loaded = import(userProvidedName);";
    await expect(compileAppSource({ "src/main.tsx": "" }, {})).rejects.toThrow(
      "Runtime dynamic imports are not allowed",
    );
  });

  it("leaves an allowlisted webfont stylesheet external so the browser fetches it", async () => {
    compiler.resolveRequest = {
      path: "https://fonts.googleapis.com/css2?family=Inter&display=swap",
      namespace: "app-source",
      importer: "src/styles.css",
      kind: "import-rule",
    };
    compiler.outputs = {
      "/out.css": {
        imports: [
          {
            path: "https://fonts.googleapis.com/css2?family=Inter",
            external: true,
          },
        ],
      },
    };

    await compileAppSource({ "src/main.tsx": "" }, {});

    // External, not bundled: the @import has to survive into the emitted CSS
    // or the browser never requests the font.
    expect(compiler.resolveResult).toEqual({
      path: "https://fonts.googleapis.com/css2?family=Inter&display=swap",
      external: true,
    });
  });

  it("refuses a font origin reached as code rather than as a stylesheet", async () => {
    // Same allowlisted origin, JavaScript resolve kind. The allowance is for
    // subresources; letting this through would make the font host a module
    // source, which is remote code execution by another name.
    compiler.resolveRequest = {
      path: "https://fonts.googleapis.com/payload.js",
      namespace: "app-source",
      importer: "src/main.tsx",
      kind: "import-statement",
    };
    await expect(compileAppSource({ "src/main.tsx": "" }, {})).rejects.toThrow(
      "Direct remote imports are not allowed",
    );
  });

  it("refuses a stylesheet import from an origin that is not allowlisted", async () => {
    compiler.resolveRequest = {
      path: "https://evil.example/exfiltrate.css?data=secret",
      namespace: "app-source",
      importer: "src/styles.css",
      kind: "import-rule",
    };
    await expect(compileAppSource({ "src/main.tsx": "" }, {})).rejects.toThrow(
      "Direct remote imports are not allowed",
    );
  });

  it("rejects undeclared bare dependencies through the compiler plugin", async () => {
    compiler.resolveRequest = {
      path: "react",
      namespace: "app-source",
      importer: "src/main.tsx",
      kind: "import-statement",
    };
    await expect(compileAppSource({ "src/main.tsx": "" }, {})).rejects.toThrow(
      "not declared. Add it with an exact version",
    );
  });

  it("resolves the first-party packed network parser without an npm dependency", async () => {
    compiler.resolveRequest = {
      path: "@lodge/network",
      namespace: "app-source",
      importer: "src/main.tsx",
      kind: "import-statement",
    };
    await compileAppSource({ "src/main.tsx": "" }, {});
    expect(compiler.resolveResult).toEqual({
      path: "@lodge/network",
      namespace: "lodge-network",
    });
  });

  it.each([
    ["@lodge/maps", "app-source", "lodge-maps"],
    ["@lodge/layout", "app-source", "lodge-layout"],
    ["@lodge/network", "lodge-maps", "lodge-network"],
  ])("bundles %s inside %s locally", async (path, namespace, expected) => {
    compiler.resolveRequest = { path, namespace, importer: "src/main.tsx", kind: "import-statement" };
    await compileAppSource({ "src/main.tsx": "" }, {});
    expect(compiler.resolveResult).toEqual({path, namespace: expected});
  });

  it("resolves the SDK's transitions module imported by its summary modules", async () => {
    compiler.resolveRequest = {
      path: "./ontology_transitions.js",
      namespace: "lodge-sdk",
      importer: "@lodge/sdk/ontology-summary",
      kind: "import-statement",
    };
    await compileAppSource({ "src/main.tsx": "" }, {});
    expect(compiler.resolveResult).toEqual({
      path: "@lodge/sdk/ontology-transitions",
      namespace: "lodge-sdk",
    });
  });

  it("resolves the SDK's summary retry module", async () => {
    compiler.resolveRequest = {
      path: "./summary_retry.js",
      namespace: "lodge-sdk",
      importer: "@lodge/sdk/ontology",
      kind: "import-statement",
    };
    await compileAppSource({ "src/main.tsx": "" }, {});
    expect(compiler.resolveResult).toEqual({
      path: "@lodge/sdk/summary-retry",
      namespace: "lodge-sdk",
    });
  });

  it("serves only the SDK's published sub-paths, not any @lodge/sdk name", async () => {
    compiler.resolveRequest = {
      path: "@lodge/sdk/ontology-entity-reads",
      namespace: "app-source",
      importer: "src/main.tsx",
      kind: "import-statement",
    };
    await compileAppSource({ "src/main.tsx": "" }, {});
    expect(compiler.resolveResult).toEqual({
      path: "@lodge/sdk/ontology-entity-reads",
      namespace: "lodge-sdk",
    });

    compiler.resolveResult = null;
    compiler.resolveRequest = { ...compiler.resolveRequest, path: "@lodge/sdk/internal" };
    await expect(compileAppSource({ "src/main.tsx": "" }, {})).rejects.toThrow(
      "not declared. Add it with an exact version",
    );
  });

  it("resolves React imports made by the trusted network module", async () => {
    compiler.resolveRequest = {
      path: "react/jsx-runtime",
      namespace: "lodge-network",
      importer: "@lodge/network",
      kind: "import-statement",
    };
    await compileAppSource(
      { "src/main.tsx": "" },
      { react: "19.2.5", "react-dom": "19.2.5" },
    );
    expect(compiler.resolveResult).toEqual({
      path: "https://esm.sh/react@19.2.5/jsx-runtime?external=react-dom",
      namespace: "remote-source",
    });
  });

  it("resolves the first-party video module and the imports it makes", async () => {
    compiler.resolveRequest = {
      path: "@lodge/video",
      namespace: "app-source",
      importer: "src/main.tsx",
      kind: "import-statement",
    };
    await compileAppSource({ "src/main.tsx": "" }, {});
    expect(compiler.resolveResult).toEqual({
      path: "@lodge/video",
      namespace: "lodge-video",
    });

    for (const [path, expected] of [
      ["react", { path: "https://esm.sh/react@19.2.5?external=react-dom", namespace: "remote-source" }],
      [
        "react/jsx-runtime",
        {
          path: "https://esm.sh/react@19.2.5/jsx-runtime?external=react-dom",
          namespace: "remote-source",
        },
      ],
      ["@lodge/sdk", { path: "@lodge/sdk", namespace: "lodge-sdk" }],
    ] as const) {
      compiler.resolveResult = null;
      compiler.resolveRequest = {
        path,
        namespace: "lodge-video",
        importer: "@lodge/video",
        kind: "import-statement",
      };
      await compileAppSource(
        { "src/main.tsx": "" },
        { react: "19.2.5", "react-dom": "19.2.5" },
      );
      expect(compiler.resolveResult).toEqual(expected);
    }
  });

  it("resolves host i18n used by the shared packed parser inside the trusted network module", async () => {
    compiler.resolveRequest = {
      path: "@/lib/i18n",
      namespace: "lodge-network",
      importer: "@lodge/network",
      kind: "import-statement",
    };
    await compileAppSource({ "src/main.tsx": "" }, {});
    expect(compiler.resolveResult).toEqual({
      path: "@lodge/network-i18n",
      namespace: "lodge-network-i18n",
    });
  });
});

describe("app compiler remote resource bounds", () => {
  it("cancels a streamed module as soon as its byte limit is exceeded", async () => {
    const cancel = vi.fn();
    const response = new Response(
      new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(new Uint8Array(6));
          controller.enqueue(new Uint8Array(6));
          controller.enqueue(new Uint8Array(6));
        },
        cancel,
      }),
    );
    await expect(
      readBoundedRemoteText({
        response,
        url: "https://esm.sh/large@1.0.0",
        maxModuleBytes: 10,
        budget: new RemoteModuleBudget(10, 100),
      }),
    ).rejects.toThrow("module is too large");
    expect(cancel).toHaveBeenCalledTimes(1);
  });

  it("enforces the shared build budget while streaming modules", async () => {
    const response = new Response(
      new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(new Uint8Array(6));
          controller.enqueue(new Uint8Array(6));
        },
      }),
    );
    await expect(
      readBoundedRemoteText({
        response,
        url: "https://esm.sh/aggregate@1.0.0",
        maxModuleBytes: 100,
        budget: new RemoteModuleBudget(10, 10),
      }),
    ).rejects.toThrow("exceeds 10 downloaded bytes");
  });

  it("never runs more than the configured remote fetch concurrency", async () => {
    const limiter = new RemoteFetchLimiter(2);
    let active = 0;
    let maximum = 0;
    await Promise.all(
      Array.from({ length: 6 }, () =>
        limiter.run(async () => {
          active += 1;
          maximum = Math.max(maximum, active);
          await new Promise((resolve) => setTimeout(resolve, 2));
          active -= 1;
        }),
      ),
    );
    expect(maximum).toBe(2);
  });
});
