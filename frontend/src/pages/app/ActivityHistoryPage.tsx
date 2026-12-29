import { useCallback, useEffect, useState } from "react";
import { Activity, Loader2 } from "lucide-react";
import { AppShell } from "../../components/workspace/AppShell";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { listActivity } from "../../lib/api";
import { formatDateTime } from "../../lib/format";
import type { ActivityItem } from "../../types/dfms";

const ACTION_FILTERS = [
  { value: "", label: "All Events" },
  { value: "file_upload", label: "Uploads" },
  { value: "file_download_started", label: "Downloads" },
  { value: "file_updated", label: "Renames & Moves" },
  { value: "file_shared", label: "Sharing" },
  { value: "file_trashed", label: "Moved to Trash" },
  { value: "file_restored", label: "Restored" },
  { value: "folder_created", label: "Folders Created" },
];

export function ActivityHistoryPage() {
  const { accessToken } = useAuth();
  const { pushToast } = useToast();
  const [items, setItems] = useState<ActivityItem[]>([]);
  const [actionFilter, setActionFilter] = useState("");
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    if (!accessToken) return;
    setLoading(true);
    try {
      const res = await listActivity(accessToken, {
        limit: 50,
        action: actionFilter || undefined,
      });
      setItems(res.items);
    } catch (err) {
      pushToast(
        "error",
        err instanceof Error ? err.message : "Failed to load activity.",
      );
    } finally {
      setLoading(false);
    }
  }, [accessToken, actionFilter, pushToast]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <AppShell
      title="Activity History"
      subtitle="Audit trail of your file uploads, downloads, shares, and workspace actions."
    >
      <div className="space-y-4">
        <div className="flex justify-end">
          <select
            aria-label="Filter by event type"
            value={actionFilter}
            onChange={(e) => setActionFilter(e.target.value)}
            className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700 outline-none focus:border-indigo-500"
          >
            {ACTION_FILTERS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        {loading ? (
          <div className="flex justify-center py-16">
            <Loader2 className="h-6 w-6 animate-spin text-indigo-600" />
          </div>
        ) : items.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-12 text-center">
            <Activity className="mx-auto h-10 w-10 text-slate-300" />
            <p className="mt-3 text-sm font-semibold text-slate-900">
              No activity recorded
            </p>
          </div>
        ) : (
          <div className="event-list divide-y divide-slate-100 rounded-2xl border border-slate-200/80 bg-white shadow-xs">
            {items.map((item) => (
              <div
                key={item.audit_id}
                className="flex flex-col justify-between gap-2 px-5 py-3.5 text-xs sm:flex-row sm:items-center"
              >
                <div>
                  <p className="font-semibold capitalize text-slate-900">
                    {item.action.replaceAll("_", " ")}
                  </p>
                  <p className="text-[11px] text-slate-500">
                    Resource: {item.resource_type}
                    {item.resource_id
                      ? ` (${item.resource_id.slice(0, 8)}…)`
                      : ""}
                  </p>
                </div>
                <span className="font-mono text-[11px] text-slate-400">
                  {formatDateTime(item.created_at)}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </AppShell>
  );
}
