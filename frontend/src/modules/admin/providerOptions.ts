import { defineText } from "@/lib/i18n";

/** The providers an operator can pick for a model or a tenant's own key;
 *  mirrors backend ``KEYED_PROVIDER_NAMES``. The login-based lane has no key
 *  and is not offered here. */
export const PROVIDER_OPTIONS = [
  { value: "openai", label: defineText("OpenAI") },
  { value: "anthropic", label: defineText("Anthropic") },
  { value: "google_ai_studio", label: defineText("Google AI Studio") },
  { value: "xai", label: defineText("xAI (Grok)") },
  { value: "mistral", label: defineText("Mistral") },
  { value: "deepseek", label: defineText("DeepSeek") },
  { value: "minimax", label: defineText("MiniMax") },
  { value: "openrouter", label: defineText("OpenRouter") },
  { value: "azure_openai", label: defineText("Azure OpenAI") },
  { value: "custom", label: defineText("Custom") },
] as const;
