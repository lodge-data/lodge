import { useEffect, useRef, useState } from "react";
import { IconSearch, IconUpload } from "@tabler/icons-react";
import { Popover as PopoverPrimitive } from "radix-ui";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useI18n } from "@/lib/i18n";
import type { SearchResult } from "../types";

export function SpatialUploadControls({
  projectId,
  refresh,
  compact = false,
}: {
  projectId: string;
  refresh: () => Promise<unknown>;
  compact?: boolean;
}) {
  const { t: i18nT } = useI18n();
  const [anchor, setAnchor] = useState<SearchResult | null>(null);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchResult[]>([]);
  const [uploading, setUploading] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const trimmed = query.trim();
    if (!projectId || !trimmed) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      const params = new URLSearchParams({
        project_id: projectId,
        q: trimmed,
        limit: "12",
        include_all: "true",
      });
      void apiFetch<{ results?: SearchResult[] }>(`/network/search?${params}`, {
        signal: controller.signal,
      })
        .then((response) => setResults(response.results ?? []))
        .catch((cause) => {
          if (!controller.signal.aborted) {
            toast.error(
              cause instanceof Error
                ? cause.message
                : i18nT("Could not search objects"),
            );
          }
        });
    }, 80);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [i18nT, projectId, query]);

  async function upload(file: File) {
    if (!anchor || !projectId) return;
    if (!file.name.toLowerCase().endsWith(".glb")) {
      toast.error(i18nT("Spatial models must be GLB files"));
      return;
    }
    const body = new FormData();
    body.set("facility_entity_id", anchor.id);
    body.set("name", file.name.replace(/\.glb$/i, ""));
    body.set("source", file);
    setUploading(true);
    try {
      await apiFetch(`/network/site-models/${encodeURIComponent(projectId)}`, {
        method: "POST",
        body,
      });
      toast.success(i18nT("Spatial model queued for validation"));
      await refresh();
    } catch (cause) {
      toast.error(
        cause instanceof Error
          ? cause.message
          : i18nT("Could not upload spatial model"),
      );
    } finally {
      setUploading(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  }

  const controls = (
    <>
      <div className="relative min-w-0 flex-1">
        <IconSearch className="pointer-events-none absolute left-2 top-2 size-4 text-zinc-400" />
        <Input
          value={anchor ? anchor.canonical_name : query}
          onChange={(event) => {
            setAnchor(null);
            setQuery(event.target.value);
            if (!event.target.value.trim()) setResults([]);
          }}
          placeholder={i18nT("Attach upload to a room…")}
          aria-label={i18nT("Room or facility")}
          className="h-8 border-white/15 bg-zinc-950 pl-7 text-xs text-zinc-100"
        />
        {!anchor && results.length > 0 ? (
          <div className="absolute mt-1 max-h-56 w-full overflow-y-auto rounded border border-white/10 bg-zinc-950 shadow-xl">
            {results.map((result) => (
              <button
                key={result.id}
                type="button"
                className="flex w-full items-center justify-between gap-2 px-2 py-1.5 text-left text-xs text-zinc-100 hover:bg-white/10"
                onClick={() => {
                  setAnchor(result);
                  setQuery("");
                  setResults([]);
                }}
              >
                <span className="truncate">{result.canonical_name}</span>
                <span className="shrink-0 text-caption text-zinc-400">
                  {result.entity_type}
                </span>
              </button>
            ))}
          </div>
        ) : null}
      </div>
      <Button
        size="sm"
        variant="secondary"
        className="h-8 gap-1.5 text-xs"
        disabled={!anchor || uploading}
        onClick={() => inputRef.current?.click()}
      >
        <IconUpload className="size-3.5" />
        {i18nT("Upload model")}
      </Button>
      <input
        ref={inputRef}
        type="file"
        accept=".glb,model/gltf-binary"
        className="sr-only"
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (file) void upload(file);
        }}
      />
    </>
  );

  if (!compact) return controls;
  const label = i18nT("Attach a spatial model");
  return (
    <PopoverPrimitive.Root>
      <Tooltip>
        <TooltipTrigger asChild>
          <PopoverPrimitive.Trigger asChild>
            <Button
              type="button"
              size="icon"
              variant="ghost"
              className="size-[30px] shrink-0 text-muted-foreground"
              aria-label={label}
            >
              <IconUpload className="size-4" />
            </Button>
          </PopoverPrimitive.Trigger>
        </TooltipTrigger>
        <TooltipContent side="bottom">{label}</TooltipContent>
      </Tooltip>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          align="start"
          sideOffset={6}
          className="z-50 flex w-80 max-w-[calc(100vw-1rem)] items-center gap-1 rounded-sm border border-border bg-popover p-2 text-popover-foreground shadow-md"
        >
          {controls}
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  );
}
