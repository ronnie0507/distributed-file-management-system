import { useEffect, useMemo, useState } from "react";
import {
  Activity,
  ArrowUpRight,
  FileText,
  Folder,
  HardDrive,
  Loader2,
  AlertCircle,
  Users,
} from "lucide-react";
import { Link } from "react-router-dom";
import { FileDetailsDrawer } from "../../components/workspace/FileDetailsDrawer";
import { AppShell } from "../../components/workspace/AppShell";
import { useAuth } from "../../context/AuthContext";
import { useUploads } from "../../context/UploadContext";
import {
  listActivity,
  listFiles,
  listFolders,
  listSharedWithMe,
} from "../../lib/api";
import {
  formatBytes,
  formatRelativeDate,
  getFileCategory,
} from "../../lib/format";
import type { ActivityItem, FileItem } from "../../types/dfms";

export function OverviewPage() {
  const { accessToken, user } = useAuth();
  const { uploadRevision } = useUploads();

  const [files, setFiles] = useState<FileItem[]>([]);
  const [totalFiles, setTotalFiles] = useState(0);
  const [totalFolders, setTotalFolders] = useState(0);
  const [sharedCount, setSharedCount] = useState(0);
  const [activity, setActivity] = useState<ActivityItem[]>([]);
  const [detailId, setDetailId] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!accessToken) return;
    let active = true;
    setLoading(true);
    setFailed(false);

    Promise.all([
      listFiles(accessToken, {
        limit: 100,
        owner_id: user?.user_id,
        sort_by: "created_at",
        sort_dir: "desc",
      }),
      listFolders(accessToken, null, true),
      listSharedWithMe(accessToken),
      listActivity(accessToken, { limit: 6 }),
    ])
      .then(([fileRes, folderRes, sharedRes, actRes]) => {
        if (!active) return;
        setFiles(fileRes.items);
        setTotalFiles(fileRes.total);
        setTotalFolders(folderRes.items.length);
        setSharedCount(sharedRes.total);
        setActivity(actRes.items);
      })
      .catch(() => { if (active) setFailed(true); })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [accessToken, user?.user_id, uploadRevision, retry]);

  const totalBytes = useMemo(
    () => files.reduce((sum, f) => sum + f.file_size, 0),
    [files],
  );

  const typeDistribution = useMemo(() => {
    const buckets: Record<string, number> = {};
    for (const f of files) {
      const cat = getFileCategory(f.mime_type, f.filename);
      buckets[cat] = (buckets[cat] ?? 0) + f.file_size;
    }
    return Object.entries(buckets).sort((a, b) => b[1] - a[1]);
  }, [files]);

  return (
    <AppShell
      title="Workspace Overview"
      subtitle="Your files, shared work and recent activity in one place."
    >
      {loading ? (
        <div className="flex items-center justify-center py-20 text-slate-500">
          <Loader2 className="h-6 w-6 animate-spin text-indigo-600" />
        </div>
      ) : failed ? (
        <div className="flex items-center gap-3 rounded-2xl bg-white p-5" role="alert">
          <AlertCircle size={18} /> Could not load your overview.
          <button className="text-indigo-600" onClick={() => setRetry(n => n + 1)}>Try again</button>
        </div>
      ) : (
        <div className="space-y-6">
          {/* Metrics */}
          <div className="metrics grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Link
              to="/app/files?view=files"
              className="group rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs transition hover:-translate-y-0.5 hover:ring-1 hover:ring-indigo-300 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
            >
              <div className="flex items-center justify-between text-xs font-medium text-slate-500 group-hover:text-indigo-700">
                <span>Total Files</span>
                <FileText className="h-4 w-4 text-indigo-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">{totalFiles}</p>
            </Link>
            <Link
              to="/app/files?view=folders"
              className="group rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs transition hover:-translate-y-0.5 hover:ring-1 hover:ring-indigo-300 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
            >
              <div className="flex items-center justify-between text-xs font-medium text-slate-500 group-hover:text-indigo-700">
                <span>Total Folders</span>
                <Folder className="h-4 w-4 text-sky-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">{totalFolders}</p>
            </Link>
            <Link
              to="/app/analytics"
              className="group rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs transition hover:-translate-y-0.5 hover:ring-1 hover:ring-indigo-300 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
            >
              <div className="flex items-center justify-between text-xs font-medium text-slate-500 group-hover:text-indigo-700">
                <span>{totalFiles > files.length ? "Latest 100 files" : "Storage used"}</span>
                <HardDrive className="h-4 w-4 text-teal-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">{formatBytes(totalBytes)}</p>
            </Link>
            <Link
              to="/app/shared"
              className="group rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs transition hover:-translate-y-0.5 hover:ring-1 hover:ring-indigo-300 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600"
            >
              <div className="flex items-center justify-between text-xs font-medium text-slate-500 group-hover:text-indigo-700">
                <span>Shared With Me</span>
                <Users className="h-4 w-4 text-violet-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">{sharedCount}</p>
            </Link>
          </div>

          <div className="grid items-start gap-6 lg:grid-cols-3">
            <div className="min-w-0 space-y-6 lg:col-span-2">
            {/* Recent Uploads */}
            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
              <div className="mb-4 flex items-center justify-between">
                <h2 className="text-sm font-semibold text-slate-900">
                  Recent Uploads
                </h2>
                <Link
                  to="/app/files"
                  className="inline-flex items-center gap-1 text-xs font-medium text-indigo-600 hover:text-indigo-700"
                >
                  View all <ArrowUpRight className="h-3.5 w-3.5" />
                </Link>
              </div>
              {files.length === 0 ? (
                <p className="py-8 text-center text-xs text-slate-500">
                  No files yet. <Link className="text-indigo-600" to="/app/uploads">Upload your first file</Link>
                </p>
              ) : (
                <div className="divide-y divide-slate-100">
                  {files.slice(0, 6).map((f) => (
                    <button
                      type="button"
                      aria-label={`View details for ${f.filename}`}
                      onClick={() => setDetailId(f.file_id)}
                      key={f.file_id}
                      className="recent-entry flex w-full text-left items-center gap-3 py-3 text-xs"
                    >
                      <FileText className="entry-icon" />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate font-medium text-slate-900">
                          {f.filename}
                        </span>
                        <span className="block text-[11px] text-slate-500">
                          {formatBytes(f.file_size)} •{" "}
                          {formatRelativeDate(f.created_at)}
                        </span>
                      </span>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                          f.availability_state === "AVAILABLE"
                            ? "bg-emerald-50 text-emerald-700"
                            : "bg-amber-50 text-amber-700"
                        }`}
                      >
                        {f.availability_state}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>

            {/* Storage by type */}
              <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
                <h2 className="mb-3 text-sm font-semibold text-slate-900">
                  Storage by type {totalFiles > files.length && "· Latest 100"}
                </h2>
                {typeDistribution.length === 0 ? (
                  <p className="text-xs text-slate-500">No data yet.</p>
                ) : (
                  <div className="space-y-2.5">
                    {typeDistribution.map(([cat, bytes]) => {
                      const pct =
                        totalBytes > 0 ? Math.round((bytes / totalBytes) * 100) : 0;
                      return (
                        <div key={cat} className="text-xs">
                          <div className="mb-1 flex justify-between">
                            <span className="capitalize text-slate-700">{cat}</span>
                            <span className="font-medium text-slate-900">
                              {formatBytes(bytes)} ({pct}%)
                            </span>
                          </div>
                          <div className="h-1.5 overflow-hidden rounded-full bg-slate-100">
                            <div
                              className="h-full rounded-full bg-indigo-600"
                              style={{ width: `${pct}%` }}
                            />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

            </div>
            <div className="min-w-0">
              <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
                <div className="mb-3 flex items-center justify-between">
                  <h2 className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
                    <Activity className="h-4 w-4 text-indigo-600" />
                    Recent Activity
                  </h2>
                  <Link
                    to="/app/activity"
                    className="text-xs font-medium text-indigo-600 hover:text-indigo-700"
                  >
                    History
                  </Link>
                </div>
                {activity.length === 0 ? (
                  <p className="text-xs text-slate-500">No recent activity.</p>
                ) : (
                  <div className="event-list space-y-2.5">
                    {activity.map((item) => (
                      <div key={item.audit_id} className="text-xs">
                        <p className="font-medium text-slate-800">
                          {item.action.replaceAll("_", " ")}
                        </p>
                        <p className="text-[11px] text-slate-400">
                          {formatRelativeDate(item.created_at)}
                        </p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
      <FileDetailsDrawer
        fileId={detailId}
        onClose={() => setDetailId(null)}
        onRestored={() => setRetry(n => n + 1)}
      />
    </AppShell>
  );
}
