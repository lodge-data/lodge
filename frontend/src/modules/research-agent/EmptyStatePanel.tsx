import type { ReactNode } from "react";
import { BrandedLogo } from "@/components/BrandedLogo";

interface EmptyStatePanelProps {
  composer: ReactNode;
}

export function EmptyStatePanel({ composer }: EmptyStatePanelProps) {
  return (
    <div className="flex h-full min-h-[420px] items-center justify-center overflow-hidden px-4">
      <div className="flex w-full max-w-2xl flex-col items-center gap-8">
        <BrandedLogo
          className="h-32 max-w-48 object-contain opacity-85"
          fallbackClassName="h-32 w-32 opacity-75"
        />
        {composer}
      </div>
    </div>
  );
}
