import { useRef, useState } from "react";
import {
  IconBuildingFactory2,
  IconFocus2,
  IconLoader2,
  IconUpload,
} from "@tabler/icons-react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { HeaderIconButton } from "../HeaderIconButton";
import type { GeoSiteModel } from "./useGeoSiteModels";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function GeoSiteModelControl({
  projectId,
  selectedNodeId,
  models,
  loading,
  onRefresh,
  onFocus,
}: {
  projectId: string;
  selectedNodeId: string | null;
  models: readonly GeoSiteModel[];
  loading: boolean;
  onRefresh: () => Promise<void>;
  onFocus: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [busy, setBusy] = useState(false);
  const selectedModels = selectedNodeId
    ? models.filter((model) => model.facility_entity_id === selectedNodeId)
    : [];

  async function mutate(
    model: GeoSiteModel,
    action: "activate" | "deactivate" | "cancel",
  ) {
    setBusy(true);
    try {
      await apiFetch(`/network/site-models/${model.id}/${action}`, {
        method: "POST",
      });
      await onRefresh();
      if (action === "activate") onFocus();
    } catch (cause) {
      toast.error(
        cause instanceof Error
          ? cause.message
          : i18nT("Could not {value0} site model", { value0: action }),
      );
    } finally {
      setBusy(false);
    }
  }

  async function upload(file: File) {
    if (!selectedNodeId) return;
    const body = new FormData();
    body.set("facility_entity_id", selectedNodeId);
    body.set("name", file.name.replace(/\.zip$/i, ""));
    body.set("source", file);
    setBusy(true);
    try {
      await apiFetch(`/network/site-models/${encodeURIComponent(projectId)}`, {
        method: "POST",
        body,
      });
      toast.success(i18nT("Site model queued for validation"));
      await onRefresh();
    } catch (cause) {
      toast.error(
        cause instanceof Error
          ? cause.message
          : i18nT("Could not upload site model"),
      );
    } finally {
      setBusy(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild disabled={!selectedNodeId}>
        <span>
          <HeaderIconButton
            label={defineSourceText("Site models")}
            disabled={!selectedNodeId}
            aria-busy={loading || busy}
          >
            {loading || busy ? (
              <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconBuildingFactory2 className="h-3.5 w-3.5" />
            )}
          </HeaderIconButton>
        </span>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-72">
        <DropdownMenuLabel className="text-xs">
          {i18nT("Site model versions")}
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        {selectedModels.length === 0 ? (
          <div className="px-2 py-2 text-xs text-muted-foreground">
            {i18nT("No model uploaded.")}
          </div>
        ) : (
          selectedModels
            .slice()
            .sort((left, right) => right.version - left.version)
            .map((model) => (
              <DropdownMenuItem
                key={model.id}
                className="flex items-center justify-between gap-2 text-xs"
                disabled={
                  busy ||
                  model.status === "failed" ||
                  model.status === "cancelled"
                }
                onSelect={(event) => {
                  event.preventDefault();
                  if (model.source_format === "glb") return;
                  void mutate(
                    model,
                    model.status === "queued" || model.status === "validating"
                      ? "cancel"
                      : model.active
                        ? "deactivate"
                        : "activate",
                  );
                }}
              >
                {i18nRich(
                  "<tag0> v {value0} · {value1} </tag0> <tag1> {value2} </tag1>",
                  {
                    value0: model.version,
                    value1: model.name,
                    tag0: (chunks) => (
                      <span className="min-w-0 truncate">{chunks}</span>
                    ),
                    value2:
                      model.status === "ready"
                        ? model.source_format === "glb"
                          ? i18nT("Spatial")
                          : model.active
                            ? i18nT("On map")
                            : i18nT("Ready")
                        : model.status,
                    tag1: (chunks) => (
                      <span className="shrink-0 text-muted-foreground">
                        {chunks}
                      </span>
                    ),
                  },
                )}
                {model.status === "ready" ? (
                  <button
                    type="button"
                    className="grid size-6 shrink-0 place-items-center rounded hover:bg-surface-hover"
                    aria-label={i18nT("Focus {value0} version {value1}", {
                      value0: model.name,
                      value1: model.version,
                    })}
                    onClick={(event) => {
                      event.stopPropagation();
                      onFocus();
                    }}
                  >
                    <IconFocus2 className="size-3.5" />
                  </button>
                ) : null}
              </DropdownMenuItem>
            ))
        )}
        <DropdownMenuSeparator />
        <div className="p-1">
          <Button
            variant="ghost"
            size="sm"
            className="h-7 w-full justify-start gap-2 text-xs"
            disabled={busy}
            onClick={() => inputRef.current?.click()}
          >
            <IconUpload className="h-3.5 w-3.5" />
            {i18nT("Upload 3D Tiles ZIP")}
          </Button>
          <input
            ref={inputRef}
            type="file"
            accept=".zip,application/zip"
            className="sr-only"
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) void upload(file);
            }}
          />
        </div>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
