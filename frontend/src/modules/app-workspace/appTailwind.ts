import { compile } from "tailwindcss";
import tailwindBaseCss from "virtual:lodge-app-tailwind-base";
import { APP_CONTROL_BASELINE_CSS } from "./appControlBaseline";
import { defineSourceText } from "@/lib/i18n";


const MAX_CANDIDATES = 10_000;
const MAX_CANDIDATE_CHARS = 256;
const SCRIPT_EXTENSIONS = [".tsx", ".ts", ".jsx", ".js"];
const LEXEME = /[^\s<>"'`{}();,]+/g;
// LEXEME splits on parentheses and commas, which would cut an arbitrary value
// such as grid-cols-[minmax(0,1fr)_auto] in half and silently drop the class.
// A second pass keeps any token whose bracketed part holds them, including one
// nested bracket as in [&_[data-state=open]]:flex. Every run is bounded by the
// candidate cap, so a long unbroken token costs linear time, not quadratic.
const BRACKETED =
  /[^\s<>"'`{}();,[\]]{0,128}\[(?:[^\s<>"'`{}[\]]|\[[^\s<>"'`{}[\]]{0,128}\]){1,256}\][^\s<>"'`{}();,[\]]{0,128}/g;

const LODGE_THEME = `
@custom-variant dark (&:where(.dark, .dark *));
@theme inline {
  --color-background: var(--background);
  --color-foreground: var(--foreground);
  --font-sans: var(--font-geist-sans), ui-sans-serif, system-ui, sans-serif, "Apple Color Emoji", "Segoe UI Emoji", "Segoe UI Symbol", "Noto Color Emoji";
  --font-mono: var(--font-geist-mono), ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", "Courier New", monospace;
  --color-sidebar-ring: var(--sidebar-ring);
  --color-sidebar-border: var(--sidebar-border);
  --color-sidebar-accent-foreground: var(--sidebar-accent-foreground);
  --color-sidebar-accent: var(--sidebar-accent);
  --color-sidebar-primary-foreground: var(--sidebar-primary-foreground);
  --color-sidebar-primary: var(--sidebar-primary);
  --color-sidebar-foreground: var(--sidebar-foreground);
  --color-sidebar: var(--sidebar);
  --color-chart-5: var(--chart-5);
  --color-chart-4: var(--chart-4);
  --color-chart-3: var(--chart-3);
  --color-chart-2: var(--chart-2);
  --color-chart-1: var(--chart-1);
  --color-ring: var(--ring);
  --color-input: var(--input);
  --color-border: var(--border);
  --color-destructive: var(--destructive);
  --color-accent-foreground: var(--accent-foreground);
  --color-accent: var(--accent);
  --color-secondary-foreground: var(--secondary-foreground);
  --color-secondary: var(--secondary);
  --color-primary-foreground: var(--primary-foreground);
  --color-primary: var(--primary);
  --color-muted-foreground: var(--muted-foreground);
  --color-muted: var(--muted);
  --color-popover-foreground: var(--popover-foreground);
  --color-popover: var(--popover);
  --color-card-foreground: var(--card-foreground);
  --color-card: var(--card);
  --radius-sm: calc(var(--radius) - 4px);
  --radius-md: calc(var(--radius) - 2px);
  --radius-lg: var(--radius);
  --radius-xl: calc(var(--radius) + 4px);
}
@tailwind utilities;
`;

// Tailwind's preflight is emitted unlayered, so cascade order decides what
// wins. The control baseline must follow preflight to beat its resets and
// precede the utilities and app CSS so classes and app rules beat it.
export const appTailwindCompilerSource = `${tailwindBaseCss}\n${APP_CONTROL_BASELINE_CSS}\n${LODGE_THEME}`;

export function extractTailwindCandidates(
  sourceFiles: Record<string, string>,
): string[] {
  const candidates = new Set<string>();
  for (const [path, source] of Object.entries(sourceFiles)) {
    if (!SCRIPT_EXTENSIONS.some((extension) => path.endsWith(extension)))
      continue;
    const lexemes = [...source.matchAll(LEXEME), ...source.matchAll(BRACKETED)];
    for (const match of lexemes) {
      const candidate = match[0];
      if (!candidate || candidate.length > MAX_CANDIDATE_CHARS) continue;
      candidates.add(candidate);
      if (candidates.size > MAX_CANDIDATES) {
        throw new Error(
          defineSourceText("App source contains more than {value0} possible Tailwind utilities.", { value0: MAX_CANDIDATES }),
        );
      }
    }
  }
  return [...candidates];
}

export async function compileAppTailwind(
  sourceFiles: Record<string, string>,
): Promise<string> {
  // Tailwind's compiler prunes theme variables against the first candidate
  // set it builds. Compile a fresh design system for each app run so one
  // workspace cannot influence which utilities another workspace receives.
  const compiler = await compile(appTailwindCompilerSource);
  return compiler.build(extractTailwindCandidates(sourceFiles));
}
