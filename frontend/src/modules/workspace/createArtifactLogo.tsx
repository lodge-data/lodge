import { forwardRef, type ReactNode } from "react";
import type { IconProps, TablerIcon } from "@tabler/icons-react";

export function createArtifactLogo(
  render: () => ReactNode,
  viewBox = "0 0 24 24",
): TablerIcon {
  return forwardRef<SVGSVGElement, IconProps>(function ArtifactLogo(
    { size = 24, className, title, stroke, ...props },
    ref,
  ) {
    void stroke;
    return (
      <svg
        ref={ref}
        viewBox={viewBox}
        width={size}
        height={size}
        className={className}
        aria-hidden="true"
        {...props}
      >
        {title ? <title>{title}</title> : null}
        {render()}
      </svg>
    );
  });
}
