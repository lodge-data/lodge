import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { defineSourceText } from "@/lib/i18n";


export type Theme = "light" | "dark" | "system";
/** Built-in Lodge palette tones. Tenant branding remains an independent
 *  CSS-variable override applied by BrandingEffects. */
// eslint-disable-next-line react-refresh/only-export-components
export const TONES = ["neutral", "warm"] as const;
export type Tone = (typeof TONES)[number];

interface ThemeContextValue {
  theme: Theme;
  resolved: "light" | "dark";
  tone: Tone;
  setTheme: (t: Theme) => void;
  setTone: (t: Tone) => void;
  /** The organization's default, used until this person picks a theme. */
  setDefaultTheme: (t: "light" | "dark" | null) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

const STORAGE_KEY = "lodge_theme";
const TONE_KEY = "lodge_tone";
/** The last organization default seen here, so the next load opens in it at once. */
const DEFAULT_THEME_KEY = "lodge_default_theme";

function storedDefaultTheme(): "light" | "dark" | null {
  const stored = localStorage.getItem(DEFAULT_THEME_KEY);
  return stored === "light" || stored === "dark" ? stored : null;
}

function getSystemTheme(): "light" | "dark" {
  return window.matchMedia("(prefers-color-scheme: dark)").matches
    ? "dark"
    : "light";
}

function applyToDOM(resolved: "light" | "dark") {
  document.documentElement.classList.toggle("dark", resolved === "dark");
  document.documentElement.classList.toggle("light", resolved === "light");
}

function applyTone(tone: Tone) {
  // Setting the attribute explicitly keeps the active default palette
  // inspectable while tenant branding can still override individual tokens.
  document.documentElement.dataset.tone = tone;
}

// eslint-disable-next-line react-refresh/only-export-components
export function normalizeStoredTone(stored: string | null): Tone {
  return stored && (TONES as readonly string[]).includes(stored)
    ? (stored as Tone)
    : "neutral";
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [chosen, setChosen] = useState<Theme | null>(() => {
    const stored = localStorage.getItem(STORAGE_KEY);
    if (stored === "light" || stored === "dark" || stored === "system")
      return stored;
    return null;
  });
  const [defaultTheme, setDefaultThemeState] = useState(storedDefaultTheme);
  const theme: Theme = chosen ?? defaultTheme ?? "light";

  const [tone, setToneState] = useState<Tone>(() => {
    const stored = localStorage.getItem(TONE_KEY);
    const normalized = normalizeStoredTone(stored);
    if (stored !== normalized) localStorage.setItem(TONE_KEY, normalized);
    return normalized;
  });

  // Track system preference changes so we re-derive when it flips
  const [systemPref, setSystemPref] = useState<"light" | "dark">(
    getSystemTheme,
  );

  const resolved = useMemo<"light" | "dark">(() => {
    return theme === "system" ? systemPref : theme;
  }, [theme, systemPref]);

  // Apply DOM classes whenever resolved changes
  useEffect(() => {
    applyToDOM(resolved);
  }, [resolved]);

  useEffect(() => {
    applyTone(tone);
  }, [tone]);

  // Listen for system preference changes
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const handler = () => setSystemPref(mq.matches ? "dark" : "light");
    mq.addEventListener("change", handler);
    return () => mq.removeEventListener("change", handler);
  }, []);

  const setTheme = useCallback((t: Theme) => {
    localStorage.setItem(STORAGE_KEY, t);
    setChosen(t);
  }, []);

  const setDefaultTheme = useCallback((t: "light" | "dark" | null) => {
    if (t) localStorage.setItem(DEFAULT_THEME_KEY, t);
    else localStorage.removeItem(DEFAULT_THEME_KEY);
    setDefaultThemeState(t);
  }, []);

  const setTone = useCallback((t: Tone) => {
    localStorage.setItem(TONE_KEY, t);
    setToneState(t);
  }, []);

  const value = useMemo(
    () => ({ theme, resolved, tone, setTheme, setTone, setDefaultTheme }),
    [theme, resolved, tone, setTheme, setTone, setDefaultTheme],
  );

  return (
    <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
  );
}

export function ScopedThemeProvider({
  resolved,
  tone,
  children,
}: {
  resolved: "light" | "dark";
  tone: Tone;
  children: ReactNode;
}) {
  const value = useMemo<ThemeContextValue>(
    () => ({
      theme: resolved,
      resolved,
      tone,
      setTheme: () => undefined,
      setTone: () => undefined,
      setDefaultTheme: () => undefined,
    }),
    [resolved, tone],
  );
  // A layout effect, so the document carries this theme before any passive
  // effect below reads its computed tokens (a hosted app captures them to
  // re-theme its frames).
  useLayoutEffect(() => {
    applyToDOM(resolved);
    applyTone(tone);
  }, [resolved, tone]);
  return (
    <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useTheme(): ThemeContextValue {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error(defineSourceText("useTheme must be used within ThemeProvider"));
  return ctx;
}
