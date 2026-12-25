import type { ReactNode } from "react";

/** A text action at the foot of a menu list. */
export function ListButton({
  onClick,
  disabled,
  children,
}: {
  onClick: () => void;
  disabled?: boolean;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      data-menu-item
      onClick={onClick}
      disabled={disabled}
      className="w-full px-3 py-1.5 text-left text-caption text-primary hover:bg-surface-hover disabled:opacity-60"
    >
      {children}
    </button>
  );
}
