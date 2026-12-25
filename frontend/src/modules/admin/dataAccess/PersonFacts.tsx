import { defineSourceText as i18nT } from "@/lib/i18n";
import { Section } from "@/components/ui/section";

function isScalar(value: unknown) {
  return value === null || typeof value !== "object";
}

function Fact({ value }: { value: unknown }) {
  if (Array.isArray(value)) {
    if (value.length === 0)
      return <span className="text-muted-foreground">{i18nT("None")}</span>;
    if (value.every(isScalar))
      return (
        <span className="break-words">
          {value.map((item) => String(item)).join(", ")}
        </span>
      );
    return (
      <ul className="grid gap-1.5">
        {value.map((item, index) => (
          <li key={index} className="rounded-lg bg-muted/40 px-2 py-1.5">
            <Fact value={item} />
          </li>
        ))}
      </ul>
    );
  }
  if (value !== null && typeof value === "object")
    return (
      <dl className="grid gap-1 border-l pl-3">
        {Object.entries(value).map(([name, item]) => (
          <div key={name} className="flex flex-wrap gap-x-3">
            <dt className="min-w-28 text-muted-foreground">{name}</dt>
            <dd className="min-w-0 flex-1">
              <Fact value={item} />
            </dd>
          </div>
        ))}
      </dl>
    );
  return (
    <span className="whitespace-pre-wrap break-words">
      {value === null ? i18nT("None") : String(value)}
    </span>
  );
}

/** Facts the identity provider vouched for, grouped by issuer. */
export function PersonFacts({
  claims,
}: {
  claims: Record<string, Record<string, unknown>>;
}) {
  const issuers = Object.entries(claims);
  return (
    <Section
      flush
      title={i18nT("Verified sign-in facts")}
      description={i18nT(
        "What the sign-in provider reports about this person. Rules can match on these.",
      )}
    >
      {issuers.length === 0 ? (
        <p className="px-4 py-6 text-center text-xs text-muted-foreground">
          {i18nT("No verified facts on file.")}
        </p>
      ) : (
        <div className="max-h-96 overflow-y-auto">
          {issuers.map(([issuer, facts]) => (
            <div key={issuer} className="border-t first:border-t-0">
              <p className="break-all bg-muted/40 px-4 py-1.5 font-mono text-caption text-muted-foreground">
                {issuer}
              </p>
              <dl>
                {Object.entries(facts).map(([name, value]) => (
                  <div
                    key={name}
                    className="flex flex-wrap gap-x-4 gap-y-1 border-t px-4 py-2 text-meta"
                  >
                    <dt className="w-40 shrink-0 font-medium">{name}</dt>
                    <dd className="min-w-0 flex-1">
                      <Fact value={value} />
                    </dd>
                  </div>
                ))}
              </dl>
            </div>
          ))}
        </div>
      )}
    </Section>
  );
}
