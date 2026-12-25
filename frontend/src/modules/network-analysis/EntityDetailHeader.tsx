import { IconRoute, IconZoomScan } from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { entityTypeMarkIcon } from "@/modules/admin/entityTypes/entityTypeMarkIcon";
import { EntityAvatar } from "@/modules/workspace/EntityAvatar";
import {
  entityTypeColor,
  entityTypeDisplayLabel,
  type EntityDetailHeaderType,
} from "./entityDetailPresentation";
import { CloseButton } from "./EntityDetailPanelParts";
import { useI18n } from "@/lib/i18n";

interface EntityDetailHeaderProps {
  entityId: string;
  displayName: string;
  entityType: EntityDetailHeaderType;
  showGraphActions: boolean;
  onClose: () => void;
  onExploreAround?: (entityId: string) => void;
  onFindPath?: (fromId: string) => void;
}

export function EntityDetailHeader({
  entityId,
  displayName,
  entityType,
  showGraphActions,
  onClose,
  onExploreAround,
  onFindPath,
}: EntityDetailHeaderProps) {
  const { t: i18nT } = useI18n();
  return (
    <header className="border-b border-border px-3 py-2">
      <div className="flex items-start gap-2">
        <EntityAvatar
          entityId={entityId}
          name={displayName}
          size={32}
          Icon={entityTypeMarkIcon(entityType.icon, entityTypeColor(entityType))}
        />
        <div className="min-w-0 flex-1">
          <h3 className="line-clamp-2 text-sm font-semibold leading-snug text-foreground">
            {displayName}
          </h3>
          <EntityTypeChip type={entityType} />
        </div>
        <CloseButton onClose={onClose} />
      </div>

      {showGraphActions && (onExploreAround || onFindPath) ? (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {onExploreAround ? (
            <Button
              type="button"
              size="xs"
              variant="outline"
              className="min-w-24 flex-1"
              onClick={() => onExploreAround(entityId)}
            >
              <IconZoomScan className="size-3" />
              {i18nT("Explore")}
            </Button>
          ) : null}
          {onFindPath ? (
            <Button
              type="button"
              size="xs"
              variant="outline"
              className="min-w-24 flex-1"
              onClick={() => onFindPath(entityId)}
            >
              <IconRoute className="size-3" />
              {i18nT("Path")}
            </Button>
          ) : null}
        </div>
      ) : null}
    </header>
  );
}

/** The entity's type, in the type's own color when it declares one. */
export function EntityTypeChip({ type }: { type: EntityDetailHeaderType }) {
  const color = entityTypeColor(type);
  const Mark = entityTypeMarkIcon(type.icon, color);
  return (
    <span
      className="mt-1 inline-flex max-w-full items-center gap-1 rounded-sm border px-1.5 py-0.5 text-caption font-medium capitalize text-muted-foreground"
      style={
        color
          ? {
              color,
              borderColor: `color-mix(in srgb, ${color} 35%, transparent)`,
              backgroundColor: `color-mix(in srgb, ${color} 8%, transparent)`,
            }
          : undefined
      }
      data-testid="entity-detail-type"
    >
      <Mark className="size-3" />
      <span className="min-w-0 break-words">{entityTypeDisplayLabel(type)}</span>
    </span>
  );
}
