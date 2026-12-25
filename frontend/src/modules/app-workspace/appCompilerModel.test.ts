import { describe, expect, it } from "vitest";
import {
  assertEsmShUrl,
  assertSelfContainedOutput,
  esmShUrl,
  isAllowedStaticAssetUrl,
  isStaticSubresourceKind,
  RemoteModuleBudget,
  resolveEntryPoint,
  resolveRelativeSource,
} from "./appCompilerModel";

describe("app compiler model", () => {
  it("resolves a conventional entry and extensionless local imports", () => {
    const files = {
      "src/main.tsx": "import App from './App'",
      "src/App.tsx": "export default function App() {}",
    };
    expect(resolveEntryPoint(files)).toBe("src/main.tsx");
    expect(resolveRelativeSource("src/main.tsx", "./App", files)).toBe(
      "src/App.tsx",
    );
  });

  it("keeps every package on the app's own copy of its declared peers", () => {
    const declared = { react: "19.2.5", "react-dom": "19.2.5", recharts: "3.10.1" };
    expect(esmShUrl("recharts", declared)).toBe(
      "https://esm.sh/recharts@3.10.1?external=react%2Creact-dom",
    );
    // The peer itself resolves to one URL whoever imports it, so the app and
    // recharts share a single React.
    expect(esmShUrl("react", declared)).toBe(
      "https://esm.sh/react@19.2.5?external=react-dom%2Crecharts",
    );
  });

  it("builds validated esm.sh package URLs", () => {
    expect(esmShUrl("react/jsx-runtime", { react: "19.2.0" })).toBe(
      "https://esm.sh/react@19.2.0/jsx-runtime",
    );
    expect(
      esmShUrl("@scope/pkg/subpath", { "@scope/pkg": "1.2.3" }),
    ).toBe("https://esm.sh/@scope/pkg@1.2.3/subpath");
    expect(() => esmShUrl("react?target=x", { react: "19.2.0" })).toThrow(
      "Unsupported package specifier",
    );
    expect(() => esmShUrl("react", {})).toThrow(
      "not declared. Add it with an exact version",
    );
    expect(() => esmShUrl("react", { react: "^19.2.0" })).toThrow(
      "must use an exact semantic version",
    );
    expect(() => esmShUrl("react", { react: "latest" })).toThrow(
      "must use an exact semantic version",
    );
    expect(() =>
      esmShUrl("react/../evil", { react: "19.2.0" }),
    ).toThrow("Unsafe package subpath");
    expect(() =>
      esmShUrl("@scope/pkg/../../evil", { "@scope/pkg": "1.2.3" }),
    ).toThrow("Unsafe package subpath");
  });

  it("rejects off-origin dependency URLs and redirects", () => {
    expect(assertEsmShUrl("/react", "https://esm.sh")).toBe(
      "https://esm.sh/react",
    );
    expect(() => assertEsmShUrl("https://evil.example/react")).toThrow(
      "Remote import is not allowed",
    );
  });

  it("accounts for cached modules in each build budget without double-counting one URL", () => {
    const budget = new RemoteModuleBudget(2, 10);
    budget.add("https://esm.sh/a", 6);
    budget.add("https://esm.sh/a", 6);
    expect(() => budget.add("https://esm.sh/b", 5)).toThrow(
      "exceeds 10 downloaded bytes",
    );
  });

  it("rejects external and runtime dynamic imports", () => {
    expect(() =>
      assertSelfContainedOutput("export {};", [
        { output: "app.js", path: "react" },
      ]),
    ).toThrow("external imports");
    expect(() =>
      assertSelfContainedOutput("const module = import(name);", []),
    ).toThrow("Runtime dynamic imports");
  });

  it("permits an allowlisted webfont in the stylesheet but never in the script", () => {
    const fonts = "https://fonts.googleapis.com/css2?family=Inter";

    expect(() =>
      assertSelfContainedOutput("export {};", [
        { output: "app.css", path: fonts },
      ]),
    ).not.toThrow();

    // The resolver only marks CSS kinds external, so this should be
    // unreachable. It is asserted anyway: the output check is a second,
    // independent layer, and a font origin must never become a module source.
    expect(() =>
      assertSelfContainedOutput("export {};", [
        { output: "app.js", path: fonts },
      ]),
    ).toThrow("external imports");
  });

  it("allowlists font origins by exact origin, not by suffix or scheme", () => {
    expect(isAllowedStaticAssetUrl("https://fonts.googleapis.com/css2")).toBe(true);
    expect(isAllowedStaticAssetUrl("https://fonts.gstatic.com/s/inter.woff2")).toBe(
      true,
    );
    // A lookalike host, a downgraded scheme, and embedded credentials are the
    // three ways an origin check gets fooled.
    expect(isAllowedStaticAssetUrl("https://fonts.googleapis.com.evil.test/x")).toBe(
      false,
    );
    expect(isAllowedStaticAssetUrl("https://evil.test/fonts.googleapis.com")).toBe(
      false,
    );
    expect(isAllowedStaticAssetUrl("http://fonts.googleapis.com/css2")).toBe(false);
    expect(
      isAllowedStaticAssetUrl("https://user:pass@fonts.googleapis.com/css2"),
    ).toBe(false);
    expect(isAllowedStaticAssetUrl("not a url")).toBe(false);
  });

  it("treats only stylesheet resolve kinds as subresources", () => {
    expect(isStaticSubresourceKind("import-rule")).toBe(true);
    expect(isStaticSubresourceKind("url-token")).toBe(true);
    for (const kind of [
      "import-statement",
      "dynamic-import",
      "require-call",
      "entry-point",
      "composes-from",
    ]) {
      expect(isStaticSubresourceKind(kind), kind).toBe(false);
    }
  });
});
