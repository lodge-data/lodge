import { describe, expect, it } from "vitest";
import { compileAppTailwind, extractTailwindCandidates } from "./appTailwind";

describe("App Workspace Tailwind", () => {
  it("extracts utilities from JSX, variants, and class composition helpers", () => {
    const candidates = extractTailwindCandidates({
      "src/App.tsx": `
        import { clsx } from "clsx";
        export default () => (
          <main className="flex min-h-screen bg-background text-foreground">
            <button className={clsx("border-border px-2", active && "hover:bg-muted/50")} />
          </main>
        );
      `,
    });

    expect(candidates).toEqual(
      expect.arrayContaining([
        "flex",
        "min-h-screen",
        "bg-background",
        "text-foreground",
        "border-border",
        "px-2",
        "hover:bg-muted/50",
      ]),
    );
  });

  it("compiles Lodge semantic utilities and normal Tailwind utilities", async () => {
    const sourceFiles = {
      "src/App.tsx": `
        export default () => (
          <main className="grid gap-2 bg-background p-3 text-foreground dark:border-border" />
        );
      `,
    };
    expect(extractTailwindCandidates(sourceFiles)).toEqual(
      expect.arrayContaining(["gap-2", "p-3"]),
    );
    const css = await compileAppTailwind(sourceFiles);

    expect(css).toContain(".grid");
    expect(css).toContain(".gap-2");
    expect(css).toContain(".bg-background");
    expect(css).toContain("background-color: var(--background)");
    expect(css).toContain(".text-foreground");
    expect(css).toContain(".dark\\:border-border");
  });

  it("orders preflight, then the plain-control baseline, then utilities", async () => {
    const css = await compileAppTailwind({
      "src/App.tsx": `export default () => <button className="border-b-2 bg-primary" />;`,
    });
    const preflightReset = css.indexOf("background-color: transparent");
    const plainButton = css.indexOf("button:where(:not([class])) {");
    const utility = css.indexOf(".border-b-2");

    // Unlayered rules resolve by specificity, then order. The baseline's
    // element-specificity selectors win over preflight only by following it,
    // and they skip any control with a class, so utilities alone style those.
    expect(preflightReset).toBeGreaterThan(-1);
    expect(plainButton).toBeGreaterThan(preflightReset);
    expect(utility).toBeGreaterThan(plainButton);
    expect(css).not.toMatch(/(^|[\s,}])button\s*\{/);
    expect(css).not.toMatch(/(^|[\s,}])button:hover/);
  });

  it("keeps native listboxes and forced-color pickers, with app utilities last", async () => {
    const css = await compileAppTailwind({
      "src/App.tsx": `<select/><details><summary>More</summary></details>
        <table><thead><tr><th className="bg-card text-right">Value</th></tr></thead></table>`,
    });
    const picker = css.slice(css.indexOf("@media (forced-colors: none)"));
    expect(picker).toContain("select:where(:not([class], [multiple])");
    expect(picker).toContain('[size="1"]');
    expect(picker).toContain("padding-inline-end: 2rem");
    expect(picker).toContain("left 0.75rem center");
    expect(picker).toContain("right 0.75rem center");
    expect(picker).toContain("summary:where(:not([class]))::after");
    expect(picker).toContain("details[open]");
    expect(picker).toContain("table:where(:not([class]))");
    expect(picker).toContain("background-color: var(--muted)");
    expect(picker).toContain("var(--selection-fill, var(--accent))");
    expect(picker.indexOf(".bg-card")).toBeGreaterThan(picker.indexOf("background-color: var(--muted)"));
  });

  it("keeps arbitrary values that contain parentheses and commas", async () => {
    const sourceFiles = {
      "src/App.tsx": `
        export default () => (
          <div className="grid lg:grid-cols-[minmax(0,1fr)_20rem] w-[min(100%,40rem)]" />
        );
      `,
    };
    expect(extractTailwindCandidates(sourceFiles)).toEqual(
      expect.arrayContaining(["lg:grid-cols-[minmax(0,1fr)_20rem]", "w-[min(100%,40rem)]"]),
    );
    const css = await compileAppTailwind(sourceFiles);
    expect(css).toContain("minmax(0,1fr) 20rem");
    expect(css).toMatch(/width: min\(100%, ?40rem\)/);
  });

  it("keeps an arbitrary variant that nests a bracket", () => {
    const sourceFiles = {
      "src/App.tsx": `<div className="[&_[data-state=open]]:flex" />`,
    };
    expect(extractTailwindCandidates(sourceFiles)).toContain("[&_[data-state=open]]:flex");
  });
});
