/** A small order list for someone who has nothing of their own at hand. Dates
 * move with today, so some orders are always late and some always on time. */
const ROWS: readonly [string, string, number, number, number, string][] = [
  ["Northstar Components", "Bearing housing", 400, -9, -4, "In transit"],
  ["Summit Castings", "Pump casing", 120, -7, 2, "Delayed"],
  ["Harbor Fasteners", "M8 bolt", 5000, -6, -6, "Delivered"],
  ["Lakeside Plastics", "Seal kit", 250, -5, -5, "Delivered"],
  ["Northstar Components", "Drive shaft", 60, 4, 12, "Delayed"],
  ["Summit Castings", "Valve body", 200, -11, 1, "Delayed"],
  ["Ridgeline Steel", "Mounting plate", 90, 3, 3, "In transit"],
  ["Harbor Fasteners", "M12 washer", 8000, 6, 5, "Confirmed"],
  ["Ridgeline Steel", "Base frame", 24, -2, 5, "In transit"],
  ["Lakeside Plastics", "Cable guide", 600, 8, 8, "Confirmed"],
  ["Prairie Electric", "Motor controller", 40, 1, 9, "Delayed"],
  ["Prairie Electric", "Wiring harness", 75, -3, -3, "Delivered"],
  ["Northstar Components", "Coupling", 180, 10, 10, "Confirmed"],
  ["Summit Castings", "Pump casing", 80, 14, 14, "Confirmed"],
  ["Prairie Electric", "Sensor board", 150, -1, 0, "In transit"],
  ["Ridgeline Steel", "Mounting plate", 110, 12, 18, "Confirmed"],
];

const day = (from: Date, offset: number) => {
  const date = new Date(from.getFullYear(), from.getMonth(), from.getDate() + offset);
  const two = (value: number) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
};

export function sampleOrders(today = new Date()): File {
  const lines = ROWS.map(([supplier, item, quantity, promised, expected, status], index) =>
    [`PO-${1001 + index}`, supplier, item, quantity, day(today, promised), day(today, expected), status].join(","),
  );
  return new File(
    [["Order,Supplier,Item,Quantity,Promised date,Expected date,Status", ...lines].join("\n") + "\n"],
    "Sample orders.csv",
    { type: "text/csv" },
  );
}
