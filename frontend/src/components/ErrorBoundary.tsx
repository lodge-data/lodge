import { Component, type ErrorInfo, type ReactNode } from "react";
import {
  ShellAlertTriangleIcon,
  ShellHomeIcon,
  ShellRefreshIcon,
} from "@/components/layout/ShellIcons";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import { captureReactError } from "@/lib/analytics/client";

interface Props {
  children: ReactNode;
  fallback?: ReactNode;
}

interface State {
  hasError: boolean;
}

function ErrorFallback({
  onRetry,
}: {
  onRetry: () => void;
}) {
  const { t } = useI18n();
  return (
    <div className="flex h-full items-center justify-center p-8">
      <div className="max-w-md text-center">
        <ShellAlertTriangleIcon className="mx-auto mb-4 h-10 w-10 text-destructive" />
        <h2 className="mb-2 text-lg font-semibold">
          {t("Something went wrong")}
        </h2>
        <p className="mb-6 text-sm text-muted-foreground">
          {t(
            "An unexpected error occurred. You can try reloading this section or go back to the home page.",
          )}
        </p>
        <div className="flex items-center justify-center gap-3">
          <Button variant="outline" size="sm" onClick={onRetry}>
            <ShellRefreshIcon className="mr-1.5 h-3.5 w-3.5" />
            {t("Try again")}
          </Button>
          <Button
            variant="default"
            size="sm"
            onClick={() => {
              window.location.href = "/";
            }}
          >
            <ShellHomeIcon className="mr-1.5 h-3.5 w-3.5" />
            {t("Go home")}
          </Button>
        </div>
      </div>
    </div>
  );
}

export class ErrorBoundary extends Component<Props, State> {
  constructor(props: Props) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError(): State {
    return { hasError: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    captureReactError(error, info.componentStack);
    console.error("[ErrorBoundary]", error.message, {
      stack: error.stack,
      componentStack: info.componentStack,
    });
  }

  render() {
    if (!this.state.hasError) {
      return this.props.children;
    }

    if (this.props.fallback) {
      return this.props.fallback;
    }

    return (
      <ErrorFallback
        onRetry={() => this.setState({ hasError: false })}
      />
    );
  }
}
