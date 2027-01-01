import { useMemo } from 'react';
import { formatValue, label, nameOf } from '../lib/format';
import { loadLinked, searchRecords, type LinkedRecord, type RecordType } from '../lib/everyType';
import { loadRecords, type Property, type Row } from '../lib/records';
import { DataTable, LoadError, Loading, useLoad, type Column } from './ui';

const MOST_ROWS = 5000;
const MOST_LINKED = 1000;
const MOST_COLUMNS = 7;

const isNumber = (property: Property) => /^(number|integer|float|decimal)/.test(property.type);

/** The properties worth a column: filled in, and not the record's own name again. */
function shownProperties(type: RecordType, rows: Row[]): Property[] {
  return type.properties.filter((property) => {
    const values = rows.map((row) => row.properties?.[property.name]);
    const filled = values.some((value) => value !== null && value !== undefined && value !== '');
    const plain = values.every((value) => typeof value !== 'object' || value === null);
    const repeatsName =
      !/^date/.test(property.type) &&
      rows.every((row) => {
        const value = String(row.properties?.[property.name] ?? '');
        return value !== '' && nameOf(row).includes(value);
      });
    return filled && plain && !repeatsName;
  });
}

/** Every record of one type, with the records each points to. */
export function RecordList({
  type,
  types,
  query = '',
  first,
  version,
  onOpen,
}: {
  type: RecordType;
  types: RecordType[];
  query?: string;
  first?: number;
  version: number;
  onOpen: (row: Row) => void;
}) {
  const fields = type.properties.map((property) => property.name);
  const whole = type.count <= MOST_ROWS;
  const search = query.trim();
  const list = useLoad(`${type.name}:${version}:${whole ? '' : search}`, async () =>
    !whole && search
      ? (await searchRecords(type.name, search, fields)).rows
      : loadRecords(type.name, fields, MOST_ROWS),
  );
  const rows = list.data ?? [];
  const ids = rows.length <= MOST_LINKED ? rows.map((row) => row.id) : [];
  const links = useLoad(`${version}:${ids.length}:${ids[0] ?? ''}:${ids.at(-1) ?? ''}`, () => loadLinked(ids));

  const visible = useMemo(() => {
    if (!search || !whole) return rows;
    const words = search.toLowerCase();
    return rows.filter((row) =>
      [nameOf(row), ...Object.values(row.properties ?? {})].some((value) =>
        String(value ?? '').toLowerCase().includes(words),
      ),
    );
  }, [rows, search, whole]);

  const columns = useMemo(() => {
    const linked = linkColumns(links.data, types, ids);
    // A property holding the linked record's name, such as its key, would show it twice.
    const properties = shownProperties(type, rows).filter(
      (property) =>
        !linked.some((column) =>
          rows.every((row) => String(row.properties?.[property.name] ?? '') === column.render(row)),
        ),
    );
    const room = Math.max(MOST_COLUMNS - 1 - linked.length, 1);
    return [
      { key: 'name', label: type.display_name, render: nameOf },
      ...linked,
      ...properties.slice(0, room).map((property): Column<Row> => ({
        key: property.name,
        label: property.display_name ?? label(property.name),
        align: isNumber(property) ? 'right' : undefined,
        property: property.name,
        render: (row) => formatValue(row.properties?.[property.name], property),
      })),
    ] as Column<Row>[];
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [type, types, rows, links.data]);

  if (list.error) {
    return <LoadError what={type.display_name.toLowerCase()} error={list.error} onRetry={list.reload} />;
  }
  if (!list.data) return <Loading what={type.display_name.toLowerCase()} />;
  return (
    <DataTable
      rows={visible}
      columns={columns}
      first={first}
      onOpen={onOpen}
      empty={search ? 'No matches' : undefined}
    />
  );
}

/** A column for each kind of record every row points to at most once, such as a lot or a customer. */
function linkColumns(
  found: Map<string, { links: LinkedRecord[]; complete: boolean }> | undefined,
  types: RecordType[],
  ids: string[],
): Column<Row>[] {
  // When a record has more links than were read, a blank cell would be a guess.
  if (!found || ids.some((id) => !found.get(id)?.complete)) return [];
  const targets = new Set<string>();
  const several = new Set<string>();
  for (const { links } of found.values()) {
    const seen = new Set<string>();
    for (const link of links.filter((item) => item.outgoing)) {
      targets.add(link.type);
      if (seen.has(link.type)) several.add(link.type);
      seen.add(link.type);
    }
  }
  return [...targets].filter((name) => !several.has(name)).slice(0, 3).map((name) => ({
    key: `link:${name}`,
    label: types.find((type) => type.name === name)?.display_name ?? label(name),
    render: (row) =>
      found.get(row.id)?.links.find((link) => link.outgoing && link.type === name)?.name ?? '—',
  }));
}
