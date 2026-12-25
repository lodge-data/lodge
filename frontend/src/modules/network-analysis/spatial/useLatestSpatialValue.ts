import { useRef } from "react";

export function useLatestSpatialValue<T>(value: T) {
  const ref = useRef(value);
  ref.current = value;
  return ref;
}
