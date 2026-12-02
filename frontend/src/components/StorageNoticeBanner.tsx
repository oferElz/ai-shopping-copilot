// Tells the user that a corrupted chat database was moved aside and replaced.
import type { StorageNotice } from '../api/client.ts';

interface Props {
  notice: StorageNotice;
  onDismiss: () => void;
}

export function StorageNoticeBanner({ notice, onDismiss }: Props) {
  return (
    <div
      data-testid="storage-notice"
      role="status"
      className="flex items-center gap-3 border-b border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-900"
    >
      <p className="flex-1">
        {notice.message} <span className="text-amber-700">(Backup: {notice.backup_file})</span>
      </p>
      <button
        type="button"
        onClick={onDismiss}
        aria-label="Dismiss storage notice"
        className="rounded-md px-2 py-1 text-lg leading-none hover:bg-amber-100"
      >
        ×
      </button>
    </div>
  );
}
