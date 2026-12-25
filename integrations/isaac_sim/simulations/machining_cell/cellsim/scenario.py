"""Work-order sets for the cell. Fictional customers and part numbers only."""

from __future__ import annotations

import random

from cellsim.types import WorkOrder

CUSTOMERS = (
    "Meridian Fluid Power",
    "Ironwood Equipment",
    "Hartwell Defense Systems",
    "Prairie Hydraulics",
)
HOUR = 3600.0
DAY = 86400.0


def default_week(seed: int = 7, orders: int = 14) -> list[WorkOrder]:
    """A week of mixed jobs released Monday and through the week, with realistic quantities,
    due dates 3 to 8 working days out, and some material that arrives late."""
    rng = random.Random(f"week|{seed}")
    quantities = {
        "manifold": (8, 16),
        "bracket": (12, 24),
        "shaft": (12, 30),
        "valve_body": (6, 12),
    }
    out = []
    for i in range(orders):
        family = rng.choice(list(quantities))
        release = rng.choice((0.0, 0.0, 4 * HOUR, DAY, DAY + 2 * HOUR, 2 * DAY, 3 * DAY))
        delayed = rng.random() < 0.25
        out.append(
            WorkOrder(
                id=f"WO-{1001 + i}",
                family=family,
                qty=rng.randint(*quantities[family]),
                due_s=release + rng.uniform(3.0, 8.0) * DAY,
                release_s=release,
                customer=rng.choice(CUSTOMERS),
                part_no=f"LP-{rng.randint(1000, 9999)}",
                material_ready_s=release + rng.uniform(4 * HOUR, 30 * HOUR) if delayed else None,
            )
        )
    return sorted(out, key=lambda w: (w.release_s, w.id))
