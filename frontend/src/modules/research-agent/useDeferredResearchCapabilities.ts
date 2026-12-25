import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import type { ResearchCapabilities } from "./ResearchViewModel";

export function useDeferredResearchCapabilities() {
  const [capabilities, setCapabilities] =
    useState<ResearchCapabilities | null>(null);

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      apiFetch<ResearchCapabilities>("/research/capabilities", {
        signal: controller.signal,
      })
        .then((payload) => {
          if (!cancelled) setCapabilities(payload);
        })
        .catch((err: unknown) => {
          if ((err as { name?: string } | null)?.name === "AbortError") return;
          if (!cancelled) setCapabilities(null);
        });
    }, 1200);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      controller.abort();
    };
  }, []);

  return capabilities;
}
