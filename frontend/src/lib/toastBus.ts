type ToastKind = "error" | "success" | "warning" | "message";

interface ToastEvent {
  kind: ToastKind;
  message: string;
}

type ToastListener = (event: ToastEvent) => void;

const listeners = new Set<ToastListener>();
const pending: ToastEvent[] = [];
const MAX_PENDING_TOASTS = 20;

function publish(event: ToastEvent) {
  if (listeners.size === 0) {
    pending.push(event);
    if (pending.length > MAX_PENDING_TOASTS) {
      pending.splice(0, pending.length - MAX_PENDING_TOASTS);
    }
    return;
  }
  listeners.forEach((listener) => listener(event));
}

export function showErrorToast(message: string) {
  publish({ kind: "error", message });
}

export function showSuccessToast(message: string) {
  publish({ kind: "success", message });
}

export function showWarningToast(message: string) {
  publish({ kind: "warning", message });
}

export function subscribeToasts(listener: ToastListener) {
  listeners.add(listener);
  if (pending.length > 0) {
    pending.splice(0).forEach((event) => listener(event));
  }
  return () => {
    listeners.delete(listener);
  };
}
