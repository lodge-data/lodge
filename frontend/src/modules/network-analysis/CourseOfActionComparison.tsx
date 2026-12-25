import type { EntityOperationType } from "@/modules/operations/entityAttentionApi";
import { Button } from "@/components/ui/button";
import { coursesOfAction } from "./courseOfAction";
import { useI18n } from "@/lib/i18n";

export function CourseOfActionComparison({
  operations,
  onPreview,
}: {
  operations: EntityOperationType[];
  onPreview?: (operationId: string) => void;
}) {
  const { t: i18nT } = useI18n();
  const courses = coursesOfAction(operations);
  if (courses.length === 0) return null;
  return (
    <section className="mt-3 first:mt-0">
      <h3 className="mb-1.5 text-caption font-semibold text-muted-foreground">
        {i18nT("Courses of action")}
      </h3>
      <div className="overflow-x-auto border-y border-border">
        <table className="w-full min-w-[560px] table-fixed text-left text-caption">
          <thead className="bg-muted/30 text-muted-foreground">
            <tr>
              <th className="w-36 px-2 py-1.5 font-medium">{i18nT("Plan")}</th>
              <th className="px-2 py-1.5 font-medium">{i18nT("Objective")}</th>
              <th className="w-20 px-2 py-1.5 font-medium">{i18nT("Time")}</th>
              <th className="w-24 px-2 py-1.5 font-medium">
                {i18nT("Feasibility")}
              </th>
              <th className="w-20 px-2 py-1.5 font-medium">{i18nT("Risk")}</th>
              <th className="w-20 px-2 py-1.5 font-medium">
                {i18nT("Confidence")}
              </th>
              {onPreview ? <th className="w-20 px-2 py-1.5" /> : null}
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {courses.map((course) => (
              <tr key={course.operationId}>
                <td className="px-2 py-2 align-top font-medium">
                  {course.name}
                  <span className="mt-0.5 block font-normal text-muted-foreground">
                    {course.routeKind} ·{" "}
                    {course.routeSource === "osrm"
                      ? i18nT("road-backed")
                      : i18nT("route")}
                  </span>
                </td>
                <td className="px-2 py-2 align-top">
                  <span className="line-clamp-2">{course.objective}</span>
                  <span className="mt-0.5 block text-muted-foreground">
                    {course.resources
                      .map((resource) => resource.name)
                      .join(", ") || i18nT("No resource")}
                  </span>
                  {course.assumptions.length > 0 ? (
                    <details className="mt-1 text-muted-foreground">
                      <summary className="cursor-pointer">
                        {i18nT("Assumptions")}
                      </summary>
                      <ul className="mt-0.5 list-disc pl-4">
                        {course.assumptions.map((assumption) => (
                          <li key={assumption}>{assumption}</li>
                        ))}
                      </ul>
                    </details>
                  ) : null}
                </td>
                <td className="px-2 py-2 align-top">
                  {i18nT("{value0} min", { value0: course.durationMinutes })}
                </td>
                <td className="px-2 py-2 align-top capitalize">
                  {course.feasibility}
                </td>
                <td className="px-2 py-2 align-top capitalize">
                  {course.expectedRisk}
                </td>
                <td className="px-2 py-2 align-top">
                  {Math.round(course.confidence * 100)}%
                </td>
                {onPreview ? (
                  <td className="px-2 py-1.5 align-top">
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      className="h-7 px-2 text-caption"
                      onClick={() => onPreview(course.operationId)}
                    >
                      {i18nT("Preview")}
                    </Button>
                  </td>
                ) : null}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
