import {
  IconCopy,
  IconEye,
  IconEyeOff,
  IconPlus,
  IconRefresh,
  IconX,
} from "@tabler/icons-react";
import { useMemo, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { defineSourceText, useI18n } from "@/lib/i18n";

export interface TokenOption {
  value: string;
  label: string;
  description?: string;
}

interface SecretInputProps {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  minLength?: number;
  generateLabel?: string;
  showGenerate?: boolean;
  readOnly?: boolean;
  "data-testid"?: string;
}

function generateSecret(bytes = 32): string {
  const buffer = new Uint8Array(bytes);
  crypto.getRandomValues(buffer);
  return Array.from(buffer, (byte) => byte.toString(16).padStart(2, "0")).join(
    "",
  );
}

export function SecretInput({
  id,
  label,
  value,
  onChange,
  placeholder,
  minLength,
  generateLabel = defineSourceText("Generate"),
  showGenerate = true,
  readOnly = false,
  "data-testid": testId,
}: SecretInputProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [visible, setVisible] = useState(false);

  async function copy() {
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      toast.success(i18nT("Secret copied"));
    } catch {
      toast.error(i18nT("Copy failed"));
    }
  }

  return (
    <div className="flex flex-col gap-1">
      <label className="text-xs font-medium" htmlFor={id}>
        {label}
        {minLength ? (
          <span className="font-normal text-muted-foreground">
            {i18nRich("( {value0} + chars)", { value0: minLength })}
          </span>
        ) : null}
      </label>
      <div className="flex gap-2">
        <Input
          id={id}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          type={visible ? "text" : "password"}
          placeholder={placeholder}
          data-testid={testId}
          autoComplete="new-password"
          readOnly={readOnly}
          className="font-mono"
        />
        {showGenerate ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => onChange(generateSecret())}
          >
            <IconRefresh className="mr-1 h-3.5 w-3.5" aria-hidden />
            {generateLabel}
          </Button>
        ) : null}
        <Button
          type="button"
          variant="outline"
          size="icon"
          onClick={() => setVisible((current) => !current)}
          aria-label={visible ? i18nT("Hide secret") : i18nT("Show secret")}
        >
          {visible ? (
            <IconEyeOff className="h-4 w-4" aria-hidden />
          ) : (
            <IconEye className="h-4 w-4" aria-hidden />
          )}
        </Button>
        <Button
          type="button"
          variant="outline"
          size="icon"
          onClick={copy}
          disabled={!value}
          aria-label={i18nT("Copy secret")}
        >
          <IconCopy className="h-4 w-4" aria-hidden />
        </Button>
      </div>
    </div>
  );
}

interface TokenListInputProps {
  id: string;
  label: string;
  value: string[];
  onChange: (value: string[]) => void;
  options: TokenOption[];
  placeholder?: string;
  customLabel?: string;
  "data-testid"?: string;
}

export function TokenListInput({
  id,
  label,
  value,
  onChange,
  options,
  placeholder = defineSourceText("Custom value"),
  customLabel = defineSourceText("Add custom"),
  "data-testid": testId,
}: TokenListInputProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [selected, setSelected] = useState("");
  const [custom, setCustom] = useState("");
  const optionByValue = useMemo(
    () => new Map(options.map((option) => [option.value, option])),
    [options],
  );
  const availableOptions = options.filter(
    (option) => !value.includes(option.value),
  );

  function addToken(next: string) {
    const trimmed = next.trim();
    if (!trimmed || value.includes(trimmed)) return;
    onChange([...value, trimmed]);
    setSelected("");
    setCustom("");
  }

  function removeToken(token: string) {
    onChange(value.filter((current) => current !== token));
  }

  return (
    <div className="flex flex-col gap-2" data-testid={testId}>
      <label className="text-xs font-medium" htmlFor={id}>
        {label}
      </label>
      <div className="flex flex-wrap gap-1">
        {value.map((token) => {
          const option = optionByValue.get(token);
          return (
            <span
              key={token}
              className="inline-flex max-w-full items-center gap-1 rounded border border-border bg-muted px-2 py-1 text-xs"
              title={option?.description}
            >
              <span className="truncate">{option?.label ?? token}</span>
              <span className="font-mono text-caption text-muted-foreground">
                {token}
              </span>
              <button
                type="button"
                className="rounded p-0.5 text-muted-foreground hover:bg-background hover:text-foreground"
                onClick={() => removeToken(token)}
                aria-label={i18nT("Remove {value0}", { value0: token })}
              >
                <IconX className="h-3 w-3" aria-hidden />
              </button>
            </span>
          );
        })}
      </div>
      <div className="flex gap-2">
        <select
          id={id}
          value={selected}
          onChange={(event) => setSelected(event.target.value)}
          className="min-w-0 flex-1 rounded border border-border bg-background px-2 py-1.5 text-sm"
        >
          <option value="">{i18nT("Choose an event or pattern")}</option>
          {availableOptions.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label} ({option.value})
            </option>
          ))}
        </select>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => addToken(selected)}
          disabled={!selected}
        >
          <IconPlus className="mr-1 h-3.5 w-3.5" aria-hidden />
          {i18nRich("Add")}
        </Button>
      </div>
      <div className="flex gap-2">
        <Input
          value={custom}
          onChange={(event) => setCustom(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === ",") {
              event.preventDefault();
              addToken(custom.replace(",", ""));
            }
          }}
          onBlur={() => addToken(custom)}
          placeholder={placeholder}
          className="font-mono"
        />
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => addToken(custom)}
          disabled={!custom.trim()}
        >
          {customLabel}
        </Button>
      </div>
    </div>
  );
}

interface AuthHeaderInputProps {
  id: string;
  value: string;
  onChange: (value: string) => void;
}

const COMMON_AUTH_HEADERS = [
  "Authorization",
  "X-API-Key",
  "X-PagerDuty-Integration-Key",
  "X-Opsgenie-API-Key",
  "X-Slack-Webhook-Token",
] as const;

export function AuthHeaderInput({ id, value, onChange }: AuthHeaderInputProps) {
  const { t: i18nT } = useI18n();
  const selected = COMMON_AUTH_HEADERS.includes(
    value as (typeof COMMON_AUTH_HEADERS)[number],
  )
    ? value
    : "custom";

  return (
    <div className="flex flex-col gap-1">
      <label className="text-xs font-medium" htmlFor={id}>
        {i18nT("Auth header")}
      </label>
      <div className="flex gap-2">
        <select
          id={id}
          value={selected}
          onChange={(event) => {
            const next = event.target.value;
            onChange(next === "custom" ? "" : next);
          }}
          className="min-w-[12rem] rounded border border-border bg-background px-2 py-1.5 text-sm"
        >
          {COMMON_AUTH_HEADERS.map((header) => (
            <option key={header} value={header}>
              {header}
            </option>
          ))}
          <option value="custom">{i18nT("Custom header")}</option>
        </select>
        {selected === "custom" ? (
          <Input
            value={value}
            onChange={(event) => onChange(event.target.value)}
            placeholder={i18nT("X-Custom-Token")}
            className="font-mono"
          />
        ) : null}
      </div>
    </div>
  );
}
