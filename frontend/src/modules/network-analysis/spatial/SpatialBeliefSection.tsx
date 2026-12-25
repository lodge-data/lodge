import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Section } from "../EntityDetailPanelParts";
import type {
  SpatialBeliefDetail,
  SpatialBeliefEvidence,
  SpatialConstraintAudit,
} from "./spatialBeliefTypes";
import { spatialEvidenceSourceLabel } from "./spatialBeliefFormat";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

export function SpatialBeliefSection({
  detail,
  loading,
  error,
  canChoose,
  onChoose,
}: {
  detail: SpatialBeliefDetail | null;
  loading: boolean;
  error: string | null;
  canChoose: boolean;
  onChoose: (transformId: string) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (loading) {
    return (
      <Section title={i18nT("Spatial belief")}>
        <Skeleton className="h-16 w-full rounded-sm" />
      </Section>
    );
  }
  if (error) {
    return (
      <Section title={i18nT("Spatial belief")}>
        <p className="border border-red-500/30 bg-red-500/5 px-2 py-1.5 text-caption text-red-500">
          {error}
        </p>
      </Section>
    );
  }
  if (!detail) return null;

  const audit = detail.belief;
  return (
    <Section
      title={
        audit
          ? i18nT(
              "{count, plural, one {Spatial belief · # source} other {Spatial belief · # sources}}",
              { count: audit.evidence_count },
            )
          : i18nT("Spatial belief")
      }
    >
      <div className="border-y border-border py-2">
        <div className="flex items-center justify-between gap-2">
          <span className="font-medium capitalize text-foreground">
            {audit?.status ?? i18nT("Single observation")}
          </span>
          {audit ? (
            <span className="text-caption text-muted-foreground">
              {i18nRich("{value0} contributing", {
                value0: audit.included_evidence_count,
              })}
            </span>
          ) : null}
        </div>
        {detail.selected_constraints.length ? (
          <ConstraintRows constraints={detail.selected_constraints} />
        ) : null}
      </div>

      {audit?.evidence.length ? (
        <div className="mt-2 max-h-64 divide-y divide-border overflow-y-auto border border-border">
          {audit.evidence.map((evidence, index) => (
            <EvidenceRow
              key={evidence.transform_id}
              evidence={evidence}
              index={index}
              selected={evidence.transform_id === detail.selected_transform_id}
              canChoose={canChoose}
              onChoose={onChoose}
            />
          ))}
        </div>
      ) : (
        <p className="mt-1.5 text-caption text-muted-foreground">
          {i18nT(
            "The current pose comes from one observation; no competing position is active at this time.",
          )}
        </p>
      )}
    </Section>
  );
}

function EvidenceRow({
  evidence,
  index,
  selected,
  canChoose,
  onChoose,
}: {
  evidence: SpatialBeliefEvidence;
  index: number;
  selected: boolean;
  canChoose: boolean;
  onChoose: (transformId: string) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <div className="bg-background px-2 py-2">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex min-w-0 items-center gap-1.5">
            <span className="truncate font-medium text-foreground">
              {spatialEvidenceSourceLabel(evidence, index)}
            </span>
            {selected ? (
              <span className="shrink-0 text-caption font-medium text-primary">
                {i18nT("Current")}
              </span>
            ) : null}
          </div>
          <div className="mt-0.5 text-caption text-muted-foreground">
            {formatPosition(evidence.position_m)} ·{" "}
            {formatConfidence(evidence.confidence)}
          </div>
          {evidence.observed_at ? (
            <div className="mt-0.5 text-caption text-muted-foreground">
              {i18nRich("Observed {value0}", {
                value0: new Date(evidence.observed_at).toLocaleString(
                  getActiveLocale(),
                ),
              })}
            </div>
          ) : null}
        </div>
        {!selected && canChoose ? (
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="h-7 shrink-0 px-2 text-caption"
            onClick={() => onChoose(evidence.transform_id)}
          >
            {i18nT("Choose")}
          </Button>
        ) : null}
      </div>
      {evidence.constraints?.length ? (
        <ConstraintRows constraints={evidence.constraints} />
      ) : null}
      <details className="mt-1 text-caption text-muted-foreground">
        <summary className="cursor-pointer">
          {i18nT("Technical evidence")}
        </summary>
        <dl className="mt-1 grid grid-cols-[5rem_minmax(0,1fr)] gap-x-2 gap-y-0.5 break-all">
          <dt>{i18nT("Claim")}</dt>
          <dd>{evidence.claim_fingerprint ?? i18nT("Not recorded")}</dd>
          <dt>{i18nT("Residual")}</dt>
          <dd>{formatDistance(evidence.residual_m)}</dd>
          <dt>{i18nT("Orientation")}</dt>
          <dd>{formatDegrees(evidence.orientation_residual_degrees)}</dd>
        </dl>
      </details>
    </div>
  );
}

function ConstraintRows({
  constraints,
}: {
  constraints: SpatialConstraintAudit[];
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <div className="mt-1.5 divide-y divide-border text-caption">
      {constraints.map((constraint) => (
        <details key={constraint.relationship_id} className="py-0.5">
          <summary className="flex cursor-pointer list-none justify-between gap-2">
            <span className="truncate capitalize text-muted-foreground">
              {constraint.kind}
            </span>
            <span className={constraintTone(constraint.status)}>
              {constraint.status}
            </span>
          </summary>
          <dl className="mt-1 grid grid-cols-[5rem_minmax(0,1fr)] gap-x-2 gap-y-0.5 break-all text-muted-foreground">
            {constraint.reason ? (
              <>
                <dt>{i18nT("Reason")}</dt>
                <dd>{constraint.reason}</dd>
              </>
            ) : null}
            {Object.entries(constraint.metrics).map(([name, value]) => (
              <MetricRow key={name} name={name} value={value} />
            ))}
            <dt>{i18nT("Tolerance")}</dt>
            <dd>
              {i18nRich("{value0} m", {
                value0: constraint.position_tolerance_m.toFixed(3),
              })}
            </dd>
            {constraint.kind === "separation" ? (
              <>
                <dt>{i18nT("Clearance")}</dt>
                <dd>
                  {i18nRich("{value0} m", {
                    value0: constraint.clearance_m.toFixed(3),
                  })}
                </dd>
              </>
            ) : null}
            <dt>{i18nT("Reference")}</dt>
            <dd>{constraint.reference_entity_id}</dd>
            {constraint.subject_geometry_basis || constraint.reference_geometry_basis ? (
              <>
                <dt>{i18nT("Geometry")}</dt>
                <dd>
                  {constraint.subject_geometry_basis === "source_visual_aabb" ||
                  constraint.reference_geometry_basis === "source_visual_aabb"
                    ? i18nT("Source-derived CAD envelope")
                    : i18nT("Declared box envelope")}
                </dd>
              </>
            ) : null}
            <dt>{i18nT("Relationship")}</dt>
            <dd>
              {constraint.relationship_type.replaceAll("_", " ")} ·{" "}
              {constraint.relationship_id}
            </dd>
          </dl>
        </details>
      ))}
    </div>
  );
}

function MetricRow({ name, value }: { name: string; value: number }) {
  const { rich: i18nRich } = useI18n();
  return (
    <>
      <dt className="capitalize">{name.replaceAll("_", " ")}</dt>
      <dd>{i18nRich("{value0} m", { value0: value.toFixed(3) })}</dd>
    </>
  );
}

function formatPosition(position: number[]): string {
  return position.length === 3
    ? position.map((value) => `${value.toFixed(2)} m`).join(", ")
    : "Position unavailable";
}

function formatConfidence(confidence: number | null): string {
  return confidence === null
    ? "Confidence unavailable"
    : `${Math.round(confidence * 100)}% confidence`;
}

function formatDistance(value: number | null): string {
  return value === null ? "Different reference frame" : `${value.toFixed(3)} m`;
}

function formatDegrees(value: number | null): string {
  return value === null ? "Different reference frame" : `${value.toFixed(1)}°`;
}

function constraintTone(status: SpatialConstraintAudit["status"]): string {
  if (status === "violated") return "capitalize text-red-500";
  if (status === "unevaluated") return "capitalize text-amber-500";
  return "capitalize text-emerald-600 dark:text-emerald-400";
}
