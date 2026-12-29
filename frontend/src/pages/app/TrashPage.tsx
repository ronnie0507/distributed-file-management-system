import { useCallback, useEffect, useState } from "react";
import { Loader2, RotateCcw, Trash2 } from "lucide-react";
import { AppShell } from "../../components/workspace/AppShell";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import {
  listTrashFiles,
  permanentDeleteFile,
  restoreFile,
} from "../../lib/api";
import { formatBytes, formatDateTime } from "../../lib/format";
import type { FileItem } from "../../types/dfms";

export function TrashPage() {
  const { accessToken } = useAuth();
  const { pushToast } = useToast();
  const [files, setFiles] = useState<FileItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());

  const load = useCallback(async () => {
    if (!accessToken) return;
    setLoading(true);
    try {
      const res = await listTrashFiles(accessToken);
      setFiles(res.items);
    } catch (err) {
      pushToast(
        "error",
        err instanceof Error ? err.message : "Failed to load Trash.",
      );
    } finally {
      setLoading(false);
    }
  }, [accessToken, pushToast]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleRestore = async (ids: string[]) => {
    if (!accessToken || ids.length === 0) return;
    try {
      await Promise.all(ids.map((id) => restoreFile(accessToken, id)));
      setSelectedIds(new Set());
      pushToast("success", `Restored ${ids.length} file(s).`);
      void load();
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "Restore failed.");
    }
  };

  const handlePermanentDelete = async (ids: string[]) => {
    if (!accessToken || ids.length === 0) return;
    if (
      !window.confirm(
        `Permanently delete ${ids.length} file(s)? Storage replicas will be purged asynchronously.`,
      )
    ) {
      return;
    }
    try {
      await Promise.all(ids.map((id) => permanentDeleteFile(accessToken, id)));
      setSelectedIds(new Set());
      pushToast("info", `Scheduled permanent cleanup for ${ids.length} file(s).`);
      void load();
    } catch (err) {
      pushToast(
        "error",
        err instanceof Error ? err.message : "Permanent delete failed.",
      );
    }
  };

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  return (
    <AppShell
      title="Trash"
      subtitle="Restore deleted files or permanently purge them from distributed storage."
    >
      <div className="space-y-4">
        {selectedIds.size > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-indigo-200 bg-indigo-50 px-4 py-2.5 text-xs text-indigo-900">
            <span className="font-semibold">{selectedIds.size} selected</span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void handleRestore(Array.from(selectedIds))}
                className="inline-flex items-center gap-1 rounded-lg bg-white px-3 py-1.5 font-medium text-slate-700 shadow-xs hover:bg-slate-50"
              >
                <RotateCcw className="h-3.5 w-3.5" /> Restore
              </button>
              <button
                type="button"
                onClick={() =>
                  void handlePermanentDelete(Array.from(selectedIds))
                }
                className="inline-flex items-center gap-1 rounded-lg bg-rose-600 px-3 py-1.5 font-medium text-white hover:bg-rose-700"
              >
                <Trash2 className="h-3.5 w-3.5" /> Delete Permanently
              </button>
            </div>
          </div>
        )}

        {loading ? (
          <div className="flex justify-center py-16">
            <Loader2 className="h-6 w-6 animate-spin text-indigo-600" />
          </div>
        ) : files.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-12 text-center">
            <Trash2 className="mx-auto h-10 w-10 text-slate-300" />
            <p className="mt-3 text-sm font-semibold text-slate-900">
              Trash is empty
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto rounded-2xl border border-slate-200/80 bg-white shadow-xs">
            <table className="file-list w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-slate-50/80 text-[11px] font-semibold text-slate-500">
                <tr>
                  <th className="w-10 px-4 py-3" />
                  <th className="px-4 py-3">File</th>
                  <th className="px-4 py-3">Size</th>
                  <th className="px-4 py-3">Deleted At</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {files.map((file) => (
                  <tr key={file.file_id} className="hover:bg-slate-50/80">
                    <td className="px-4 py-3">
                      <input
                        type="checkbox"
                        checked={selectedIds.has(file.file_id)}
                        onChange={() => toggleSelect(file.file_id)}
                        aria-label={`Select ${file.filename}`}
                      />
                    </td>
                    <td className="px-4 py-3 font-medium text-slate-900">
                      {file.filename}
                    </td>
                    <td className="px-4 py-3 text-slate-600">
                      {formatBytes(file.file_size)}
                    </td>
                    <td className="px-4 py-3 text-slate-500">
                      {formatDateTime(file.deleted_at)}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="inline-flex items-center gap-1">
                        <button
                          type="button"
                          onClick={() => void handleRestore([file.file_id])}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50"
                        >
                          <RotateCcw className="h-3 w-3" /> Restore
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            void handlePermanentDelete([file.file_id])
                          }
                          className="inline-flex items-center gap-1 rounded-lg bg-rose-50 px-2.5 py-1 text-[11px] font-medium text-rose-700 hover:bg-rose-100"
                        >
                          <Trash2 className="h-3 w-3" /> Purge
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </AppShell>
  );
}
