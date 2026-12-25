import { defineSourceText } from "@/lib/i18n";
import { IconPhoto } from "@tabler/icons-react";

import { HeaderIconButton } from "../HeaderIconButton";

export function GeoImageryControl({
  enabled,
  available,
  onChange,
}: {
  enabled: boolean;
  available: boolean;
  onChange: (enabled: boolean) => void;
}) {
  const label = available
    ? defineSourceText("{value0} imagery captured at the current map time", { value0: enabled ? defineSourceText("Hide") : defineSourceText("Show") })
    : defineSourceText("Select an entity with georeferenced imagery");
  return (
    <HeaderIconButton
      label={label}
      disabled={!available}
      aria-pressed={enabled}
      variant={enabled ? "secondary" : "ghost"}
      data-testid="geo-imagery-toggle"
      onClick={() => onChange(!enabled)}
    >
      <IconPhoto className="h-3.5 w-3.5" />
    </HeaderIconButton>
  );
}
