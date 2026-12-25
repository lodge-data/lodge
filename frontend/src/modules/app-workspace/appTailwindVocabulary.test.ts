import { __unstable__loadDesignSystem } from "tailwindcss";
import { describe, expect, it } from "vitest";
import { appTailwindCompilerSource } from "./appTailwind";

// The backend's source review decides whether an app class name is a Tailwind
// utility without running Tailwind. It reads this vocabulary, generated from
// the same design system the app compiler builds with, so a Tailwind upgrade
// or a Lodge theme change fails here until the file is regenerated with
// `npx vitest run src/modules/app-workspace/appTailwindVocabulary.test.ts --update`.
const VOCABULARY_PATH =
  "../../../../backend/modules/app_workspaces/tailwind_utilities.json";

type Root = {
  /** Takes any integer, as in p-13 or z-7. */
  integer: boolean;
  /** Takes a decimal step, as in size-3.5. */
  decimal: boolean;
  /** Takes a fraction, as in w-1/3. */
  fraction: boolean;
  /** Takes every theme color, as in bg-primary or text-muted-foreground. */
  colors: boolean;
  /** Named values beyond numbers and theme colors, as in size-full. */
  values: string[];
};

const NUMERIC_VALUE = /^\d+(?:\.\d+)?(?:\/\d+)?$/;
// Negative and container forms are spelled from their positive roots.
const isBaseName = (name: string) => !name.startsWith("-") && !name.startsWith("@");

async function appTailwindVocabulary() {
  const system = await __unstable__loadDesignSystem(appTailwindCompilerSource);
  const compiles = (candidate: string) =>
    system.candidatesToCss([candidate])[0] !== null;
  const roots = [...system.utilities.keys("functional")].filter(isBaseName);
  const rootSet = new Set(roots);

  const named = new Map<string, Set<string>>(roots.map((root) => [root, new Set()]));
  for (const [name] of system.getClassList()) {
    // A class can belong to more than one root, as border-b-2 does to border
    // and border-b. The longest root that owns it is the one it was listed for.
    for (let end = name.length; end > 0; end = name.lastIndexOf("-", end - 1)) {
      const root = name.slice(0, end);
      if (end === name.length || !rootSet.has(root)) continue;
      const value = name.slice(end + 1);
      if (!NUMERIC_VALUE.test(value)) named.get(root)?.add(value);
      break;
    }
  }

  // caret takes nothing but colors, so the values it shares with bg are the
  // theme colors and color keywords such as current and transparent.
  const caret = named.get("caret") ?? new Set<string>();
  const colors = [...(named.get("bg") ?? [])].filter((value) => caret.has(value));
  const colorSet = new Set(colors);
  const describeRoot = (root: string): Root => {
    const takesColors = colors.every((color) => named.get(root)?.has(color));
    return {
      integer: compiles(`${root}-7`),
      decimal: compiles(`${root}-1.5`),
      fraction: compiles(`${root}-3/7`),
      colors: takesColors,
      values: [...(named.get(root) ?? [])]
        .filter((value) => !(takesColors && colorSet.has(value)))
        .sort(),
    };
  };

  return {
    // A bare root such as border or rounded is a utility on its own.
    static: [
      ...new Set([
        ...[...system.utilities.keys("static")].filter(isBaseName),
        ...roots.filter((root) => compiles(root)),
      ]),
    ].sort(),
    colors: colors.sort(),
    functional: Object.fromEntries(
      roots.sort().map((root) => [root, describeRoot(root)]),
    ),
  };
}

describe("App Workspace Tailwind vocabulary", () => {
  it("matches the vocabulary the backend source review reads", async () => {
    const vocabulary = await appTailwindVocabulary();

    expect(vocabulary.functional.size).toMatchObject({ decimal: true });
    expect(vocabulary.functional.size.values).toContain("full");
    expect(vocabulary.colors).toContain("muted-foreground");
    await expect(`${JSON.stringify(vocabulary, null, 1)}\n`).toMatchFileSnapshot(
      VOCABULARY_PATH,
    );
  });
});
