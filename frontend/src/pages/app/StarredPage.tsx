import { useCallback, useEffect, useState } from "react";
import { Download, Eye, Info, Loader2, Star } from "lucide-react";
import { AppShell } from "../../components/workspace/AppShell";
import { FileDetailsDrawer } from "../../components/workspace/FileDetailsDrawer";
import { FilePreviewModal } from "../../components/workspace/FilePreviewModal";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { downloadFileBlob, listStarredFiles, unstarFile } from "../../lib/api";
import { formatBytes, formatRelativeDate } from "../../lib/format";
import type { FileItem } from "../../types/dfms";

export function StarredPage() {
  const { accessToken } = useAuth();
  const { pushToast } = useToast();
  const [files, setFiles] = useState<FileItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [previewFile, setPreviewFile] = useState<FileItem | null>(null);
  const [detailFileId, setDetailFileId] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!accessToken) return;
    setLoading(true);
    try {
      const res = await listStarredFiles(accessToken);
      setFiles(res.items);
    } catch (err) {
      pushToast(
        "error",
        err instanceof Error ? err.message : "Failed to load starred files.",
      );
    } finally {
      setLoading(false);
    }
  }, [accessToken, pushToast]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleDownload = async (file: FileItem) => {
    if (!accessToken) return;
    try {
      const blob = await downloadFileBlob(accessToken, file.file_id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = file.filename;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "Download failed.");
    }
  };

  const handleUnstar = async (file: FileItem) => {
    if (!accessToken) return;
    try {
      await unstarFile(accessToken, file.file_id);
      setFiles((prev) => prev.filter((f) => f.file_id !== file.file_id));
      pushToast("info", `Removed star from ${file.filename}`);
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "Failed to unstar.");
    }
  };

  return (
    <AppShell
      title="Starred Files"
      subtitle="Quick access to files you marked as important."
    >
      {loading ? (
        <div className="flex justify-center py-16">
          <Loader2 className="h-6 w-6 animate-spin text-indigo-600" />
        </div>
      ) : files.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-12 text-center">
          <Star className="mx-auto h-10 w-10 text-slate-300" />
          <p className="mt-3 text-sm font-semibold text-slate-900">
            No starred files
          </p>
          <p className="mt-1 text-xs text-slate-500">
            Star files in My Files to pin them here.
          </p>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-2xl border border-slate-200/80 bg-white shadow-xs">
          <table className="file-list w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50/80 text-[11px] font-semibold text-slate-500">
              <tr>
                <th className="px-4 py-3">File</th>
                <th className="px-4 py-3">Size</th>
                <th className="px-4 py-3">Modified</th>
                <th className="px-4 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {files.map((file) => (
                <tr key={file.file_id} className="hover:bg-slate-50/80">
                  <td className="px-4 py-3 font-medium text-slate-900">
                    {file.filename}
                  </td>
                  <td className="px-4 py-3 text-slate-600">
                    {formatBytes(file.file_size)}
                  </td>
                  <td className="px-4 py-3 text-slate-500">
                    {formatRelativeDate(file.updated_at)}
                  </td>
                  <td className="px-4 py-3 text-right">
                    <div className="inline-flex items-center gap-1 text-slate-400">
                      <button
                        type="button"
                        onClick={() => void handleUnstar(file)}
                        title="Unstar"
                        className="rounded p-1.5 text-amber-400 hover:bg-slate-100"
                      >
                        <Star className="h-3.5 w-3.5 fill-amber-400" />
                      </button>
                      <button
                        type="button"
                        onClick={() => setPreviewFile(file)}
                        title="Preview"
                        className="rounded p-1.5 hover:bg-slate-100 hover:text-slate-700"
                      >
                        <Eye className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDownload(file)}
                        title="Download"
                        className="rounded p-1.5 hover:bg-slate-100 hover:text-slate-700"
                      >
                        <Download className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => setDetailFileId(file.file_id)}
                        title="Details"
                        className="rounded p-1.5 hover:bg-slate-100 hover:text-slate-700"
                      >
                        <Info className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <FilePreviewModal
        file={previewFile}
        onClose={() => setPreviewFile(null)}
        onDownload={handleDownload}
      />
      <FileDetailsDrawer
        fileId={detailFileId}
        onClose={() => setDetailFileId(null)}
      />
    </AppShell>
  );
}
