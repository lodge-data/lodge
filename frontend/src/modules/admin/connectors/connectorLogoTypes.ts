import type { ReactNode } from "react";
import type { LocalizedText } from "@/lib/i18n";

interface ImageLogoSpec {
  kind: "image";
  label: LocalizedText;
  src: string;
}

interface InlineLogoSpec {
  kind: "inline";
  viewBox: string;
  label: LocalizedText;
  paths: ReactNode;
}

/** No bundled brand mark: the generic plug icon, named after the service. */
interface PlugLogoSpec {
  kind: "plug";
  label: LocalizedText;
}

export type ConnectorLogoSpec = ImageLogoSpec | InlineLogoSpec | PlugLogoSpec;
