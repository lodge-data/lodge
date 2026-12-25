# Lodge Logistics Control tutorial data

This package contains the four source tables used in the Lodge Free hands-on tutorial:

- `suppliers.csv` — supplier identity, location, performance, risk, and ownership.
- `facilities.csv` — receiving sites, location, output, and operational ownership.
- `shipments.csv` — inbound shipments, current position, and persisted OSRM road routes.
- `delivery_exceptions.csv` — route alerts, projected delay, exposure, and prepared recovery plans.

The companies, shipments, and alerts are fictional evaluation data. The road geometry is a
persisted OSRM response included so the tutorial remains reproducible and never estimates
straight-line routes.

Upload all four CSV files together from **Library → New → Upload files**. Review that each
file routes to **Data table**, then follow the current walkthrough at
https://docs.lodgelabs.ai/getting-started/guided-walkthrough.
