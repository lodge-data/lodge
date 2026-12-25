import { ADMIN_ASSET_KIND_OPTIONS, assetKindLabel } from "./adminAssetKinds";

export function AssetKindSelect({
  id,
  value,
  onChange,
  options = ADMIN_ASSET_KIND_OPTIONS,
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  options?: readonly string[];
}) {
  return (
    <select
      id={id}
      className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
      value={value}
      onChange={(event) => onChange(event.target.value)}
    >
      {options.map((kind) => (
        <option key={kind} value={kind}>
          {assetKindLabel(kind)}
        </option>
      ))}
    </select>
  );
}
