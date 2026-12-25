import type { EntityOperationType } from "@/modules/operations/entityAttentionApi";

export function operationForDriver(
  operations: EntityOperationType[],
  driver: string | null,
): EntityOperationType | undefined {
  if (!driver) return undefined;
  return operations.find(
    (operation) => operation.adapter_config?.driver === driver,
  );
}
