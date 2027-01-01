import { lodgeRef } from '@lodge/sdk';
import { compareText, formatValue, label, nameOf } from '../lib/format';
import { loadLinked, type LinkedRecord, type RecordType } from '../lib/everyType';
import type { Row } from '../lib/records';
import { Dialog, IconTile, LoadError, Loading, toneAt, typeIcon, useLoad } from './ui';

/** One record: its properties and the records linked to it. */
export function RecordDialog({
  row,
  type,
  types,
  onOpenLinked,
  onClose,
}: {
  row: Row;
  type: RecordType;
  types: RecordType[];
  onOpenLinked: (linked: LinkedRecord) => void;
  onClose: () => void;
}) {
  const linked = useLoad(row.id, async () => (await loadLinked([row.id])).get(row.id));
  const groups = new Map<string, LinkedRecord[]>();
  for (const link of linked.data?.links ?? []) {
    groups.set(link.type, [...(groups.get(link.type) ?? []), link]);
  }
  const tone = (name: string) => {
    const index = types.findIndex((item) => item.name === name);
    return types[index]?.color ?? toneAt(Math.max(index, 0));
  };
  return (
    <Dialog
      title={nameOf(row)}
      subtitle={type.display_name}
      icon={<IconTile icon={typeIcon(type.icon)} tone={tone(type.name)} />}
      onClose={onClose}
    >
      <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm sm:grid-cols-3">
        {type.properties.map((property) => (
          <div key={property.name} className="min-w-0">
            <dt className="text-xs text-muted-foreground">
              {property.display_name ?? label(property.name)}
            </dt>
            <dd className="break-words" {...lodgeRef(row.id, property.name)}>
              {formatValue(row.properties?.[property.name], property)}
            </dd>
          </div>
        ))}
      </dl>
      {linked.error && (
        <div className="mt-5"><LoadError what="linked records" error={linked.error} onRetry={linked.reload} /></div>
      )}
      {!linked.data && !linked.error && <Loading what="linked records" />}
      {[...groups].map(([name, links]) => {
        const of = types.find((item) => item.name === name);
        const more = linked.data?.complete ? '' : '+';
        return (
          <section key={name} className="mt-5">
            <h3 className="mb-2 text-xs text-muted-foreground">
              {of?.display_name ?? label(name)} · {links.length}{more}
            </h3>
            <div className="flex flex-wrap gap-2">
              {links.sort((a, b) => compareText(a.name, b.name)).map((link) => {
                const Icon = typeIcon(of?.icon);
                return (
                  <button
                    key={`${link.relationship}-${link.id}`}
                    type="button"
                    className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-border px-2 py-1 text-sm hover:bg-accent"
                    onClick={() => onOpenLinked(link)}
                  >
                    <Icon size={14} style={{ color: tone(name) }} aria-hidden />
                    {link.name}
                  </button>
                );
              })}
            </div>
          </section>
        );
      })}
    </Dialog>
  );
}
