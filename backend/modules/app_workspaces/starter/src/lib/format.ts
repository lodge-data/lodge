/** How names, numbers and dates are written on screen. */
import type { Property, Row } from './records';

export const NONE = '—';

/** sale_date, saleDate -> Sale date */
export function label(name: string): string {
  const words = name.replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/[_-]+/g, ' ').trim();
  return words.charAt(0).toUpperCase() + words.slice(1).toLowerCase();
}

export const nameOf = (row: Row): string => row.canonical_name || row.id;

export const compareText = (a: string, b: string): number =>
  a.localeCompare(b, undefined, { numeric: true });

export function formatNumber(value: number, digits = 2): string {
  return value.toLocaleString(undefined, { maximumFractionDigits: digits });
}

/** A day is shown as that day everywhere; a moment is shown in the viewer's time. */
export function formatDate(value: string): string {
  const day = { month: 'short', day: 'numeric', year: 'numeric' } as const;
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    return new Date(`${value}T00:00:00Z`).toLocaleDateString(undefined, { ...day, timeZone: 'UTC' });
  }
  const moment = new Date(value);
  if (Number.isNaN(moment.getTime())) return value;
  return moment.toLocaleString(undefined, { ...day, hour: 'numeric', minute: '2-digit' });
}

/** A number that names something (a year, a zip code) reads wrong as 2,026. */
const isCode = (name: string) => /(^|_)(id|year|zip|code|number|no|phone)$/i.test(name);

export function formatValue(value: unknown, property: Pick<Property, 'name' | 'type'>): string {
  if (value === null || value === undefined || value === '') return NONE;
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (Array.isArray(value)) {
    return value.map((item) => formatValue(item, property)).join(', ') || NONE;
  }
  if (typeof value === 'object') return JSON.stringify(value);
  if (/^date/.test(property.type)) return formatDate(String(value));
  if (typeof value === 'number') return isCode(property.name) ? String(value) : formatNumber(value);
  const text = String(value);
  return /^[a-z]+(_[a-z]+)+$/.test(text) ? label(text) : text;
}
