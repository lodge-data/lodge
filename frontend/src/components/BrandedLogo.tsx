import { useState } from "react";
import { Brand } from "@/components/Brand";
import { useBranding } from "@/hooks/useBranding";

interface BrandedLogoProps {
  className: string;
  fallbackClassName: string;
  fallbackAlt?: string;
}

export function BrandedLogo({
  className,
  fallbackClassName,
  fallbackAlt = "Lodge",
}: BrandedLogoProps) {
  const branding = useBranding();
  const logoUrl = branding?.logo_url?.trim();
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const logoAlt = branding?.display_name
    ? `${branding.display_name} logo`
    : "Organization logo";

  if (logoUrl && failedUrl !== logoUrl) {
    return (
      <img
        src={logoUrl}
        alt={logoAlt}
        className={className}
        draggable={false}
        onError={() => setFailedUrl(logoUrl)}
      />
    );
  }

  return (
    <Brand
      variant="icon"
      className={fallbackClassName}
      alt={fallbackAlt}
    />
  );
}
