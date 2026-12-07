export function ErrorState({
  title = "Something went wrong",
  message = "Please try again. If it keeps happening, contact support.",
  onRetry,
}: {
  title?: string;
  message?: string;
  onRetry?: () => void;
}) {
  return (
    <div role="alert" className="p-8">
      <h2 className="text-lg font-semibold">{title}</h2>
      <p className="mt-2 text-slate-600">{message}</p>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="mt-4 rounded bg-slate-800 px-3 py-1.5 text-white"
        >
          Try again
        </button>
      )}
    </div>
  );
}
