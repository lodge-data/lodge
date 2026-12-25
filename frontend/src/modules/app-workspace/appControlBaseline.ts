/**
 * Lodge's look for plain form controls, compiled between Tailwind's preflight
 * and its utilities.
 *
 * Only a control with no class attribute is plain. A control with classes is
 * styled by those classes (Tailwind utilities or the app's own CSS) on top of
 * preflight, so these defaults never leave a box border, padding or fill that
 * the classes did not ask for.
 *
 * The :where() wrapper keeps each selector at element specificity (0,0,1).
 * Coming after preflight, that beats preflight's equal-specificity resets;
 * app CSS is emitted later still, so an app's own `button { ... }` rule beats
 * these defaults the same way.
 */
// A size greater than one or a multiple select is a listbox, not a dropdown.
const dropdown = 'select:where(:not([class], [multiple]):is(:not([size]), [size="1"], [size="0"]))';
const disclosure = ":where(details:not([class])) > summary:where(:not([class]))";

export const APP_CONTROL_BASELINE_CSS = `
button:where(:not([class])),
input:where(:not([class])),
select:where(:not([class])),
textarea:where(:not([class])) {
  min-width: 0;
  border: 1px solid var(--input);
  border-radius: max(0px, calc(var(--radius) - 2px));
  color: var(--foreground);
  background: var(--background);
  font: inherit;
}

button:where(:not([class])),
input:where(:not([class])),
select:where(:not([class])) {
  min-height: 1.75rem;
}

button:where(:not([class])) {
  padding: 0.25rem 0.625rem;
  background: var(--secondary);
  color: var(--secondary-foreground);
}

button:where(:not([class])):hover:where(:not(:disabled)) {
  background: var(--accent);
  color: var(--accent-foreground);
}

input:where(:not([class])),
select:where(:not([class])),
textarea:where(:not([class])) {
  padding: 0.25rem 0.5rem;
}

/* Keep the native picker and reserve space for a theme-colored chevron.
   Gradients require neither an image URL nor an exception to the app CSP. */
@media (forced-colors: none) {
  ${dropdown} {
    appearance: none;
    padding-inline-end: 2rem;
    background-image:
      linear-gradient(45deg, transparent 35%, currentColor 40% 60%, transparent 65%),
      linear-gradient(-45deg, transparent 35%, currentColor 40% 60%, transparent 65%);
    background-position: right 1rem center, right 0.75rem center;
    background-repeat: no-repeat;
    background-size: 0.25rem 0.25rem;
  }
  ${dropdown}:where(:dir(rtl)) {
    background-position: left 0.75rem center, left 1rem center;
  }
}

${disclosure} {
  display: block;
  position: relative;
  padding: 0.625rem 0.25rem;
  padding-inline-end: 2rem;
  cursor: pointer;
  font-weight: 550;
  list-style: none;
}

${disclosure}::-webkit-details-marker {
  display: none;
}

${disclosure}::after {
  content: "";
  position: absolute;
  inset-inline-end: 0.75rem;
  top: 50%;
  width: 0.4375rem;
  height: 0.4375rem;
  border: solid currentColor;
  border-width: 0 1.5px 1.5px 0;
  transform: translateY(-75%) rotate(45deg);
  pointer-events: none;
}

:where(details[open]:not([class])) > summary:where(:not([class]))::after {
  transform: translateY(-25%) rotate(225deg);
}

${disclosure}:focus-visible {
  outline: 2px solid var(--ring);
  outline-offset: -2px;
  border-radius: var(--radius);
}

/* Opt out when a table supplies its own styling. Keep specificity at one
   element so app rules and utilities can override individual cells. */
table:where(:not([class])) {
  border: 1px solid var(--border);
  border-radius: var(--radius);
  border-spacing: 0;
  border-collapse: separate;
}

:where(table:not([class]) > thead > tr) > th {
  background-color: var(--muted);
  color: var(--foreground);
  font-weight: 550;
}

:where(table:not([class]) > thead > tr:first-child) > th:where(:first-child) {
  border-start-start-radius: var(--radius);
}

:where(table:not([class]) > thead > tr:first-child) > th:where(:last-child) {
  border-start-end-radius: var(--radius);
}

:where(table:not([class]) > :last-child > tr:last-child) > :is(th, td) {
  border-bottom: 0;
}

:where(table:not([class]) > tbody) > tr:where([aria-selected="true"]) {
  background-color: var(--selection-fill, var(--accent));
}

/* These apply to every control, classed or not, at no more than the
   specificity of one pseudo-class (0,1,0). That beats preflight's
   element-level resets, and a utility such as opacity-75, cursor-default or
   outline-none, emitted later at equal or higher specificity, still wins. */
:where(button:not(:disabled)) {
  cursor: pointer;
}

:where(button, input, select, textarea):disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

:where(button, input, select, textarea, a):focus-visible {
  outline: 2px solid var(--ring);
  outline-offset: 2px;
}
`;
