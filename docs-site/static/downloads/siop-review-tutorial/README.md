# Lodge SIOP Review tutorial data

Fictional evaluation data for Northfield Flow Products, a mid-market maker of
pumps, valves, and pump controls with plants in Racine, WI and Joliet, IL.

- `plants.csv` - the two plants, their managers, master schedulers, and capacity.
- `items.csv` - twelve finished-good items with cost, lead time, service level,
  the safety stock the ERP holds today (set 2025-06-16), and on-hand inventory.
- `monthly_shipments.csv` - twelve months of shipped units per item
  (2025-12 through 2026-11).
- `plan_lines.csv` - the sales forecast, finance budget, and plant build plan
  for each item for 2027-01 through 2027-03.

Upload all four CSV files together from **Library -> New -> Upload files**, then
follow the walkthrough at
https://docs.lodgelabs.ai/walkthroughs/siop-review.
