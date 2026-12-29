import { useCallback, useEffect, useState } from "react";
import { Download, Eye, Info, Loader2, Users } from "lucide-react";
import { AppShell } from "../../components/workspace/AppShell";
import { FileDetailsDrawer } from "../../components/workspace/FileDetailsDrawer";
import { FilePreviewModal } from "../../components/workspace/FilePreviewModal";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { downloadFileBlob, listSharedWithMe } from "../../lib/api";
import { formatBytes, formatDateTime } from "../../lib/format";
import type { FileItem, SharedFileItem } from "../../types/dfms";

export function SharedWithMePage() {
  const { accessToken } = useAuth();
  const { pushToast } = useToast();
  const [files, setFiles] = useState<SharedFileItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [previewFile, setPreviewFile] = useState<FileItem | null>(null);
  const [detailFileId, setDetailFileId] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!accessToken) return;
    setLoading(true);
    try {
      const res = await listSharedWithMe(accessToken);
      setFiles(res.items);
    } catch (err) {
      pushToast(
        "error",
        err instanceof Error ? err.message : "Failed to load shared files.",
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

  return (
    <AppShell
      title="Shared With Me"
      subtitle="Files shared with your account by other DFMS users."
    >
      {loading ? (
        <div className="flex justify-center py-16">
          <Loader2 className="h-6 w-6 animate-spin text-indigo-600" />
        </div>
      ) : files.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-12 text-center">
          <Users className="mx-auto h-10 w-10 text-slate-300" />
          <p className="mt-3 text-sm font-semibold text-slate-900">
            No files shared with you
          </p>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-2xl border border-slate-200/80 bg-white shadow-xs">
          <table className="file-list w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50/80 text-[11px] font-semibold text-slate-500">
              <tr>
                <th className="px-4 py-3">File</th>
                <th className="px-4 py-3">Owner</th>
                <th className="px-4 py-3">Permission</th>
                <th className="px-4 py-3">Size</th>
                <th className="hidden px-4 py-3 md:table-cell">Shared / Expiry</th>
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
                    {file.owner_username}{" "}
                    <span className="text-slate-400">({file.owner_email})</span>
                  </td>
                  <td className="px-4 py-3">
                    <span className="rounded-full bg-indigo-50 px-2 py-0.5 text-[10px] font-semibold uppercase text-indigo-700">
                      {file.permission_role}
                    </span>
                  </td>
                  <td className="px-4 py-3 text-slate-600">
                    {formatBytes(file.file_size)}
                  </td>
                  <td className="hidden px-4 py-3 text-slate-500 md:table-cell">
                    {formatDateTime(file.shared_at)}
                    {file.expires_at
                      ? ` • Exp ${formatDateTime(file.expires_at)}`
                      : ""}
                  </td>
                  <td className="px-4 py-3 text-right">
                    <div className="inline-flex items-center gap-1 text-slate-400">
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
