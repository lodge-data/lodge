import {
  Children,
  Fragment,
  cloneElement,
  isValidElement,
  type ReactElement,
  type ReactNode,
} from "react";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { defineSourceText } from "@/lib/i18n";

export function ActionTooltipGroup({ children }: { children: ReactNode }) {
  return flattenActionChildren(children).map((child, index) => {
    const label = actionTooltipLabel(child);
    const actionChild = compactActionChild(child);
    const componentName = isValidElement(child)
      ? actionComponentName(child.type)
      : null;
    if (componentName && actionComponentManagesTooltip(componentName)) {
      return <Fragment key={actionKey(child, index)}>{actionChild}</Fragment>;
    }
    if (!label)
      return <Fragment key={actionKey(child, index)}>{actionChild}</Fragment>;
    return (
      <ShellTooltip key={actionKey(child, index)} label={label}>
        <span className="inline-flex">{actionChild}</span>
      </ShellTooltip>
    );
  });
}

function actionComponentManagesTooltip(componentName: string): boolean {
  switch (componentName) {
    case "AssetRenameButton":
    case "BundleExportButton":
    case "CitationButton":
      return true;
    default:
      return false;
  }
}

function flattenActionChildren(children: ReactNode): ReactNode[] {
  const flattened: ReactNode[] = [];
  Children.forEach(children, (child) => {
    if (child === null || child === undefined || typeof child === "boolean") {
      return;
    }
    if (isValidElement(child) && child.type === Fragment) {
      const props = child.props as { children?: ReactNode };
      flattened.push(...flattenActionChildren(props.children));
      return;
    }
    flattened.push(child);
  });
  return flattened;
}

function compactActionChild(child: ReactNode): ReactNode {
  if (!isValidElement(child)) return child;
  const componentName = actionComponentName(child.type);
  if (!componentName || !actionComponentAcceptsIconOnly(componentName)) {
    return child;
  }
  return cloneElement(child as ReactElement<Record<string, unknown>>, {
    iconOnly: true,
  });
}

function actionTooltipLabel(child: ReactNode): string | null {
  if (!isValidElement(child)) return null;
  const props = child.props as Record<string, unknown> & {
    children?: ReactNode;
  };
  for (const key of ["aria-label", "title", "label", "triggerLabel"]) {
    const value = props[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  const componentName = actionComponentName(child.type);
  if (componentName) {
    const mapped = actionComponentLabel(componentName);
    if (mapped) return mapped;
  }
  const text = collectActionText(props.children);
  return text || null;
}

function actionComponentName(type: unknown): string | null {
  if (typeof type === "string") return type;
  if (typeof type !== "function") return null;
  const named = type as { displayName?: string; name?: string };
  return named.displayName ?? named.name ?? null;
}

function actionComponentLabel(componentName: string): string | null {
  switch (componentName) {
    case "AssetRenameButton":
      return defineSourceText("Rename");
    case "AssetShareButton":
      return defineSourceText("Share");
    case "BundleExportButton":
      return defineSourceText("Export");
    case "CitationButton":
      return defineSourceText("Cite source");
    case "WorkspaceMaterializeButton":
      return defineSourceText("Materialize");
    default:
      return null;
  }
}

function actionComponentAcceptsIconOnly(componentName: string): boolean {
  switch (componentName) {
    case "AssetRenameButton":
    case "AssetShareButton":
    case "BundleExportButton":
    case "CitationButton":
    case "WorkspaceMaterializeButton":
      return true;
    default:
      return false;
  }
}

function collectActionText(node: ReactNode): string {
  const parts: string[] = [];
  Children.forEach(node, (child) => {
    if (typeof child === "string" || typeof child === "number") {
      parts.push(String(child));
      return;
    }
    if (isValidElement(child)) {
      const props = child.props as { children?: ReactNode };
      const nested = collectActionText(props.children);
      if (nested) parts.push(nested);
    }
  });
  return parts.join(" ").replace(/\s+/g, " ").trim();
}

function actionKey(child: ReactNode, index: number): string {
  if (isValidElement(child) && child.key !== null) return String(child.key);
  return `action-${index}`;
}
