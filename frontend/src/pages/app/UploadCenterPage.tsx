import { useEffect, useState, type DragEvent } from "react";
import {
  CheckCircle2,
  FolderUp,
  RotateCcw,
  UploadCloud,
  X,
  XCircle,
} from "lucide-react";
import { AppShell } from "../../components/workspace/AppShell";
import { useAuth } from "../../context/AuthContext";
import { MAX_UPLOAD_BYTES, useUploads } from "../../context/UploadContext";
import { listFolders } from "../../lib/api";
import { formatBytes } from "../../lib/format";
import type { FolderItem } from "../../types/dfms";

export function UploadCenterPage() {
  const { accessToken } = useAuth();
  const { tasks, enqueueUploads, retryTask, cancelTask, clearCompleted } =
    useUploads();
  const [folders, setFolders] = useState<FolderItem[]>([]);
  const [targetFolderId, setTargetFolderId] = useState<string>("");
  const [dragging, setDragging] = useState(false);

  useEffect(() => {
    if (!accessToken) return;
    listFolders(accessToken, null, true)
      .then((res) => setFolders(res.items))
      .catch(() => {});
  }, [accessToken]);

  const handleFiles = (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    enqueueUploads(Array.from(fileList), targetFolderId || null);
  };

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragging(false);
    handleFiles(e.dataTransfer.files);
  };

  const overallProgress =
    tasks.length === 0
      ? 0
      : Math.round(
          tasks.reduce((sum, t) => sum + t.progress, 0) / tasks.length,
        );

  return (
    <AppShell
      title="Upload Center"
      subtitle="Upload files or folders with real-time SHA-256 verification and node replication."
    >
      <div className="space-y-6">
        {/* Destination Folder Selector */}
        <div className="flex flex-col justify-between gap-3 rounded-2xl border border-slate-200/80 bg-white p-4 shadow-xs sm:flex-row sm:items-center">
          <div className="text-xs">
            <p className="font-semibold text-slate-900">Destination Folder</p>
            <p className="text-slate-500">
              Max file size: {formatBytes(MAX_UPLOAD_BYTES)}
            </p>
          </div>
          <select
            value={targetFolderId}
            onChange={(e) => setTargetFolderId(e.target.value)}
            aria-label="Destination folder"
            className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-800 outline-none focus:border-indigo-500"
          >
            <option value="">My Files (Root)</option>
            {folders.map((f) => (
              <option key={f.folder_id} value={f.folder_id}>
                {f.name}
              </option>
            ))}
          </select>
        </div>

        {/* Dropzone */}
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={handleDrop}
          className={`flex flex-col items-center justify-center rounded-2xl border-2 border-dashed p-12 text-center transition-colors ${
            dragging
              ? "border-indigo-500 bg-indigo-50/70"
              : "border-slate-300 bg-white hover:border-indigo-400"
          }`}
        >
          <UploadCloud className="h-10 w-10 text-indigo-600" />
          <h2 className="mt-3 text-sm font-semibold text-slate-900">
            Drag & drop files here
          </h2>
          <p className="mt-1 text-xs text-slate-500">
            Or select multiple files or an entire folder from your device.
          </p>
          <div className="mt-5 flex flex-wrap justify-center gap-3">
            <label className="cursor-pointer rounded-xl bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700">
              Select Files
              <input
                type="file"
                multiple
                className="sr-only"
                onChange={(e) => {
                  handleFiles(e.target.files);
                  e.target.value = "";
                }}
              />
            </label>
            <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50">
              <FolderUp className="h-3.5 w-3.5" />
              Select Folder
              <input
                type="file"
                webkitdirectory=""
                multiple
                className="sr-only"
                onChange={(e) => {
                  handleFiles(e.target.files);
                  e.target.value = "";
                }}
              />
            </label>
          </div>
        </div>

        {/* Queue */}
        {tasks.length > 0 && (
          <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
            <div className="mb-4 flex items-center justify-between">
              <div>
                <h3 className="text-sm font-semibold text-slate-900">
                  Transfer Queue ({tasks.length})
                </h3>
                <p className="text-xs text-slate-500">
                  Overall progress: {overallProgress}%
                </p>
              </div>
              <button
                type="button"
                onClick={clearCompleted}
                className="text-xs font-medium text-slate-500 hover:text-slate-900"
              >
                Clear finished
              </button>
            </div>

            <div className="space-y-3">
              {tasks.map((task) => (
                <div
                  key={task.id}
                  className="rounded-xl border border-slate-200 p-3.5 text-xs"
                >
                  <div className="flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <p className="truncate font-medium text-slate-900">
                        {task.file.name}
                      </p>
                      <p className="text-[11px] text-slate-500">
                        {formatBytes(task.file.size)} •{" "}
                        {task.status === "completed"
                          ? "Stored & verified"
                          : task.status === "uploading"
                            ? `${task.progress}%`
                            : task.error ?? task.status}
                      </p>
                    </div>
                    <div className="flex items-center gap-1.5">
                      {(task.status === "uploading" || task.status === "queued") && (
                        <button
                          type="button"
                          onClick={() => cancelTask(task.id)}
                          aria-label="Cancel upload"
                          className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                        >
                          <X className="h-4 w-4" />
                        </button>
                      )}
                      {task.status === "failed" && (
                        <button
                          type="button"
                          onClick={() => retryTask(task.id)}
                          aria-label="Retry upload"
                          className="rounded p-1 text-indigo-600 hover:bg-indigo-50"
                        >
                          <RotateCcw className="h-4 w-4" />
                        </button>
                      )}
                      {task.status === "completed" && (
                        <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                      )}
                      {task.status === "failed" && (
                        <XCircle className="h-4 w-4 text-rose-600" />
                      )}
                    </div>
                  </div>
                  <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-100">
                    <div
                      className={`h-full transition-all ${
                        task.status === "failed"
                          ? "bg-rose-500"
                          : task.status === "completed"
                            ? "bg-emerald-500"
                            : "bg-indigo-600"
                      }`}
                      style={{ width: `${task.progress}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </AppShell>
  );
}
