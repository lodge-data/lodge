import { useI18n } from "@/lib/i18n";
import type { EntityDetail } from "./entity-types";
import { humanize } from "./entityDetailFacts";

export function NodeSummaryRelationships({
  relationships,
  onNavigate,
}: {
  relationships: EntityDetail["relationships"];
  onNavigate?: (nodeId: string) => void;
}) {
  const { t: i18nT } = useI18n();
  if (!relationships.length) return null;
  return (
    <div className="mt-2 border-t border-border pt-2">
      <div className="mb-1 text-caption font-medium text-muted-foreground">
        {i18nT("Connections")}
      </div>
      <div className="space-y-0.5">
        {relationships.slice(0, 4).map((relationship) => {
          const key =
            relationship.id ??
            `${relationship.relationship_type}:${relationship.entity_id}`;
          const content = (
            <>
              <span className="min-w-0 flex-1 whitespace-pre-wrap [overflow-wrap:anywhere] text-left text-foreground">
                {relationship.entity_name}
              </span>
              <span className="min-w-0 max-w-[40%] whitespace-pre-wrap text-right [overflow-wrap:anywhere] text-caption text-muted-foreground">
                {humanize(relationship.relationship_type)}
              </span>
            </>
          );
          return onNavigate ? (
            <button
              key={key}
              type="button"
              data-testid="node-summary-relationship"
              onClick={() => onNavigate(relationship.entity_id)}
              className="flex w-full items-start gap-2 rounded px-1 py-0.5 text-caption hover:bg-surface-hover"
            >
              {content}
            </button>
          ) : (
            <div
              key={key}
              data-testid="node-summary-relationship"
              className="flex items-start gap-2 px-1 py-0.5 text-caption"
            >
              {content}
            </div>
          );
        })}
      </div>
    </div>
  );
}
