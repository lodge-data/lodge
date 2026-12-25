import { transform } from "esbuild-wasm";
import { describe, expect, it } from "vitest";
import {
  APP_NETWORK_I18N_MODULE_SOURCE,
  APP_NETWORK_MODULE_SOURCE,
} from "./appNetworkModule";
import { APP_SDK_MODULE_SOURCE } from "./appSdkModule";
import { NODE_SIZE_VALUES } from "../network-analysis/nodeSize";

describe("app network virtual module", () => {
  it("ships the packed parser and a compilable native workspace embed", async () => {
    expect(APP_NETWORK_MODULE_SOURCE).toContain(
      "export const EmbeddedNetworkWorkspace",
    );
    expect(APP_NETWORK_MODULE_SOURCE).toContain(
      "export const EmbeddedNetworkPane",
    );
    expect(APP_NETWORK_MODULE_SOURCE).toContain("embed_options");
    expect(APP_NETWORK_MODULE_SOURCE).toContain(
      'networkRpc("networkEmbedCommand"',
    );
    expect(APP_NETWORK_MODULE_SOURCE).toContain(
      'src={"/app-network-embed-host.html#" + encodeURIComponent(id)}',
    );
    expect(APP_NETWORK_MODULE_SOURCE).toContain(
      "if (rect.width <= 0 || rect.height <= 0) return",
    );
    expect(APP_NETWORK_MODULE_SOURCE).toContain(
      'networkRpc("networkEmbedLayout"',
    );
    expect(APP_NETWORK_MODULE_SOURCE).toContain(
      "const observer = new ResizeObserver(syncLayout)",
    );
    expect(APP_NETWORK_MODULE_SOURCE).not.toContain(
      'window.addEventListener("scroll"',
    );
    // A pane's "Where this came from" is relayed only from its own frame,
    // with the pane's offset added here, over the host's value-menu bridge.
    expect(APP_NETWORK_MODULE_SOURCE).toContain(
      "if (!frame || event.source !== frame.contentWindow) return;",
    );
    expect(APP_NETWORK_MODULE_SOURCE).toContain('networkRpc("valueMenu"');
    await expect(
      transform(APP_NETWORK_MODULE_SOURCE, {
        loader: "tsx",
        format: "esm",
        target: "es2022",
      }),
    ).resolves.toMatchObject({
      code: expect.stringContaining("networkEmbedMount"),
    });
  });

  it("exposes nodeSize with the pane's own vocabulary", () => {
    // The prop the app author reads and the values the pane accepts are one
    // list, so the SDK cannot advertise a size the pane would refuse.
    expect(APP_NETWORK_MODULE_SOURCE).toContain(
      `const NODE_SIZE_VALUES = ${JSON.stringify(NODE_SIZE_VALUES)};`,
    );
    expect(APP_NETWORK_MODULE_SOURCE).toContain("nodeSize,");
    expect(APP_NETWORK_MODULE_SOURCE).toContain(
      "nodeSize: resolveNodeSize(nodeSize),",
    );
    // Documented where an author reading the component finds it.
    expect(APP_NETWORK_MODULE_SOURCE).toContain(
      '"uniform" (default) -- every node the same size',
    );
  });

  it("ships a dependency-free formatter for packed-parser diagnostics", async () => {
    expect(APP_NETWORK_I18N_MODULE_SOURCE).not.toContain("@/lib/i18n");
    await expect(
      transform(APP_NETWORK_I18N_MODULE_SOURCE, {
        loader: "js",
        format: "esm",
        target: "es2022",
      }),
    ).resolves.toMatchObject({
      code: expect.stringContaining("defaultMessage.replace"),
    });
  });
});

describe("app SDK virtual module", () => {
  it("is valid ECMAScript module source", async () => {
    await expect(
      transform(APP_SDK_MODULE_SOURCE, {
        loader: "ts",
        format: "esm",
        target: "es2022",
      }),
    ).resolves.toMatchObject({
      code: expect.stringContaining("arguments: args"),
    });
  });
});
