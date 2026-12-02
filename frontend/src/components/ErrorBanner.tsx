// A dismissible error banner with an optional action button (e.g. Retry).
interface Props {
  message: string;
  onDismiss?: () => void;
  action?: { label: string; onClick: () => void } | undefined;
}

export function ErrorBanner({ message, onDismiss, action }: Props) {
  return (
    <div
      data-testid="error-banner"
      role="alert"
      className="flex items-center gap-3 border-b border-red-200 bg-red-50 px-4 py-2 text-sm text-red-800"
    >
      <p className="flex-1">{message}</p>
      {action && (
        <button
          type="button"
          onClick={action.onClick}
          className="rounded-md border border-red-300 bg-white px-2 py-1 font-medium hover:bg-red-100"
        >
          {action.label}
        </button>
      )}
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dismiss"
          className="rounded-md px-2 py-1 text-lg leading-none hover:bg-red-100"
        >
          ×
        </button>
      )}
    </div>
  );
}
