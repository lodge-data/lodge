import { toast } from "sonner";
import { useState } from "react";
import { apiFetch } from "@/api/client";
import type { LLMModelCreate } from "@/api/types";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useI18n } from "@/lib/i18n";
import { PROVIDER_OPTIONS } from "./providerOptions";

interface AddModalProps {
  onClose: () => void;
  onSaved: () => void;
}

export function AddModelModal({ onClose, onSaved }: AddModalProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [provider, setProvider] = useState("openai");
  const [modelId, setModelId] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [contextWindow, setContextWindow] = useState("");
  const [inputPrice, setInputPrice] = useState("");
  const [outputPrice, setOutputPrice] = useState("");
  const [embeddingDimensions, setEmbeddingDimensions] = useState("");
  const [supportsTools, setSupportsTools] = useState(false);
  const [supportsEmbedding, setSupportsEmbedding] = useState(false);
  const [saving, setSaving] = useState(false);

  const submit = async () => {
    if (!modelId.trim() || !displayName.trim()) return;
    const body: LLMModelCreate = {
      provider,
      model_id: modelId.trim(),
      display_name: displayName.trim(),
      context_window: contextWindow ? Number(contextWindow) : null,
      input_price_per_1m: inputPrice ? Number(inputPrice) : null,
      output_price_per_1m: outputPrice ? Number(outputPrice) : null,
      supports_tools: supportsTools,
      supports_embedding: supportsEmbedding,
      embedding_dimensions:
        supportsEmbedding && embeddingDimensions
          ? Number(embeddingDimensions)
          : null,
    };
    setSaving(true);
    try {
      await apiFetch("/admin/models", {
        method: "POST",
        body: JSON.stringify(body),
      });
      onSaved();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Create failed"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{i18nT("Add custom model")}</DialogTitle>
          <DialogDescription>
            {i18nT(
              "Register a model that the agent can route to. Pricing is used for cost estimates only.",
            )}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-2 text-xs">
          <label className="block">
            <span className="mb-0.5 block text-muted-foreground">
              {i18nT("Provider")}
            </span>
            <select
              value={provider}
              onChange={(e) => setProvider(e.target.value)}
              className="w-full rounded border border-border bg-background px-2 py-1"
            >
              {PROVIDER_OPTIONS.map((p) => (
                <option key={p.value} value={p.value}>
                  {i18nT(p.label)}
                </option>
              ))}
            </select>
          </label>
          <label className="block">
            <span className="mb-0.5 block text-muted-foreground">
              {i18nT("Model ID")}
            </span>
            <input
              type="text"
              value={modelId}
              onChange={(e) => setModelId(e.target.value)}
              placeholder={i18nT("e.g. my-finetune-v2")}
              className="w-full rounded border border-border bg-background px-2 py-1 font-mono"
            />
          </label>
          <label className="block">
            <span className="mb-0.5 block text-muted-foreground">
              {i18nT("Display name")}
            </span>
            <input
              type="text"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              className="w-full rounded border border-border bg-background px-2 py-1"
            />
          </label>
          <div className="grid grid-cols-3 gap-2">
            <label className="block">
              <span className="mb-0.5 block text-muted-foreground">
                {i18nT("Context")}
              </span>
              <input
                type="number"
                value={contextWindow}
                onChange={(e) => setContextWindow(e.target.value)}
                placeholder="128000"
                className="w-full rounded border border-border bg-background px-2 py-1"
              />
            </label>
            <label className="block">
              <span className="mb-0.5 block text-muted-foreground">
                {i18nT("In $/1M")}
              </span>
              <input
                type="number"
                step="0.01"
                value={inputPrice}
                onChange={(e) => setInputPrice(e.target.value)}
                placeholder="2.50"
                className="w-full rounded border border-border bg-background px-2 py-1"
              />
            </label>
            <label className="block">
              <span className="mb-0.5 block text-muted-foreground">
                {i18nT("Out $/1M")}
              </span>
              <input
                type="number"
                step="0.01"
                value={outputPrice}
                onChange={(e) => setOutputPrice(e.target.value)}
                placeholder="10.00"
                className="w-full rounded border border-border bg-background px-2 py-1"
              />
            </label>
          </div>
          <div className="flex gap-3">
            <label className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={supportsTools}
                onChange={(e) => setSupportsTools(e.target.checked)}
              />
              {i18nRich("Supports tools")}
            </label>
            <label className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={supportsEmbedding}
                onChange={(e) => setSupportsEmbedding(e.target.checked)}
              />
              {i18nRich("Embedding model")}
            </label>
          </div>
          {supportsEmbedding && (
            <label className="block">
              <span className="mb-0.5 block text-muted-foreground">
                {i18nT("Embedding dimensions")}
              </span>
              <input
                type="number"
                value={embeddingDimensions}
                onChange={(e) => setEmbeddingDimensions(e.target.value)}
                placeholder="1536"
                className="w-full rounded border border-border bg-background px-2 py-1"
              />
            </label>
          )}
        </div>
        <DialogFooter>
          <Button variant="ghost" size="sm" onClick={onClose}>
            {i18nT("Cancel")}
          </Button>
          <Button
            size="sm"
            onClick={submit}
            disabled={!modelId.trim() || !displayName.trim() || saving}
          >
            {saving ? i18nT("Saving...") : i18nT("Add")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
