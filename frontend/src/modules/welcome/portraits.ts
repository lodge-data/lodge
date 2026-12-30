/** The clay picture for a kind of object, found from its name. */
const PORTRAITS: readonly [string, string][] = [
  ["shipment", "shipment delivery truck vehicle carrier freight trip load fleet van transport"],
  ["person", "person people employee driver contact user patient student lead owner rep candidate member agent staff worker technician operator attendee guest player prospect"],
  ["supplier", "supplier vendor manufacturer plant factory producer"],
  ["customer", "customer client account company facility warehouse store building organization branch business partner site office"],
  ["contract", "contract agreement policy document license permit lease quote proposal report file rfq bid"],
  ["invoice", "invoice payment bill transaction expense charge cost budget price receipt deal opportunity revenue subscription"],
  ["order", "order inventory stock lot batch pallet purchase"],
  ["product", "product item sku part material package good component listing"],
  ["machine", "machine equipment asset device tool sensor press robot"],
  ["place", "location address region city territory country stop route place zone property"],
  ["task", "task issue ticket project job inspection checklist case defect exception alert incident request risk"],
  ["message", "message email call note conversation comment review feedback post campaign"],
  ["calendar", "event appointment meeting schedule shift booking visit reservation session"],
];
const BY_WORD = new Map(
  PORTRAITS.flatMap(([picture, words]) => words.split(" ").map((word) => [word, picture] as const)),
);

/** The last word names the thing: a "customer order" is an order. */
export function portraitFor(name: string): string {
  const words = name.toLowerCase().split(/[^a-z]+/).filter(Boolean).reverse();
  for (const word of words) {
    const found =
      BY_WORD.get(word) ??
      BY_WORD.get(word.replace(/s$/, "")) ??
      BY_WORD.get(word.replace(/ies$/, "y"));
    if (found) return found;
  }
  return "record";
}
