interface StateBannerProps {
  variant?: "info" | "warning" | "error";
  title?: string;
  message: string;
  onRetry?: () => void;
}

export function StateBanner({
  variant = "info",
  title,
  message,
  onRetry,
}: StateBannerProps) {
  return (
    <div
      className={`state-banner ${variant}`}
      role={variant === "error" ? "alert" : "status"}
    >
      {title && <strong>{title}: </strong>}
      <span>{message}</span>
      {onRetry && (
        <button
          type="button"
          className="btn"
          style={{ marginLeft: 12 }}
          onClick={onRetry}
        >
          Retry
        </button>
      )}
    </div>
  );
}
