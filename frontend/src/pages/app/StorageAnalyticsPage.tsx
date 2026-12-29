import { useEffect, useMemo, useState } from "react";
import { BarChart3, Loader2 } from "lucide-react";
import { AppShell } from "../../components/workspace/AppShell";
import { useAuth } from "../../context/AuthContext";
import { listFiles, listFolders } from "../../lib/api";
import { formatBytes, getFileCategory } from "../../lib/format";
import type { FileItem } from "../../types/dfms";

export function StorageAnalyticsPage() {
  const { accessToken, user } = useAuth();
  const [total, setTotal] = useState(0);
  const [files, setFiles] = useState<FileItem[]>([]);
  const [folderCount, setFolderCount] = useState(0);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!accessToken) return;
    let active = true;
    setLoading(true);
    Promise.all([
      listFiles(accessToken, { limit: 100, owner_id: user?.user_id }),
      listFolders(accessToken, null, true),
    ])
      .then(([fRes, dRes]) => {
        if (!active) return;
        setFiles(fRes.items);
        setTotal(fRes.total);
        setFolderCount(dRes.items.length);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [accessToken, user?.user_id]);

  const totalBytes = useMemo(
    () => files.reduce((s, f) => s + f.file_size, 0),
    [files],
  );

  const byType = useMemo(() => {
    const map: Record<string, { count: number; bytes: number }> = {};
    for (const f of files) {
      const cat = getFileCategory(f.mime_type, f.filename);
      if (!map[cat]) map[cat] = { count: 0, bytes: 0 };
      map[cat].count += 1;
      map[cat].bytes += f.file_size;
    }
    return Object.entries(map).sort((a, b) => b[1].bytes - a[1].bytes);
  }, [files]);

  const sizeBuckets = useMemo(() => {
    const buckets = [
      { label: "< 100 KB", count: 0 },
      { label: "100 KB – 1 MB", count: 0 },
      { label: "1 MB – 10 MB", count: 0 },
      { label: "> 10 MB", count: 0 },
    ];
    for (const f of files) {
      if (f.file_size < 100 * 1024) buckets[0].count += 1;
      else if (f.file_size < 1024 * 1024) buckets[1].count += 1;
      else if (f.file_size < 10 * 1024 * 1024) buckets[2].count += 1;
      else buckets[3].count += 1;
    }
    return buckets;
  }, [files]);

  const uploadsByDay = useMemo(() => {
    const map: Record<string, number> = {};
    for (const f of files) {
      if (!f.created_at) continue;
      const day = f.created_at.slice(0, 10);
      map[day] = (map[day] ?? 0) + 1;
    }
    return Object.entries(map)
      .sort((a, b) => a[0].localeCompare(b[0]))
      .slice(-10);
  }, [files]);

  return (
    <AppShell
      title="Storage Analytics"
      subtitle={total > files.length ? `Showing storage and trends for ${files.length} of ${total} files.` : "Explore file sizes, formats and upload trends."}
    >
      {loading ? (
        <div className="flex justify-center py-16">
          <Loader2 className="h-6 w-6 animate-spin text-indigo-600" />
        </div>
      ) : files.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-12 text-center">
          <BarChart3 className="mx-auto h-10 w-10 text-slate-300" />
          <p className="mt-3 text-sm font-semibold text-slate-900">
            No storage analytics yet
          </p>
          <p className="mt-1 text-xs text-slate-500">
            Upload files to see real-time consumption and type breakdowns.
          </p>
        </div>
      ) : (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-3">
            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
              <p className="text-xs text-slate-500">Storage analyzed</p>
              <p className="mt-1 text-2xl font-bold text-slate-900">
                {formatBytes(totalBytes)}
              </p>
            </div>
            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
              <p className="text-xs text-slate-500">Files Analyzed</p>
              <p className="mt-1 text-2xl font-bold text-slate-900">
                {files.length}
              </p>
            </div>
            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
              <p className="text-xs text-slate-500">Folders</p>
              <p className="mt-1 text-2xl font-bold text-slate-900">
                {folderCount}
              </p>
            </div>
          </div>

          <div className="grid gap-6 lg:grid-cols-2">
            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
              <h2 className="mb-4 text-sm font-semibold text-slate-900">
                Storage by File Type
              </h2>
              <div className="space-y-3">
                {byType.map(([cat, info]) => {
                  const pct =
                    totalBytes > 0
                      ? Math.round((info.bytes / totalBytes) * 100)
                      : 0;
                  return (
                    <div key={cat} className="text-xs">
                      <div className="mb-1 flex justify-between">
                        <span className="font-medium capitalize text-slate-800">
                          {cat} ({info.count})
                        </span>
                        <span className="text-slate-600">
                          {formatBytes(info.bytes)} • {pct}%
                        </span>
                      </div>
                      <div className="h-2 overflow-hidden rounded-full bg-slate-100">
                        <div
                          className="h-full rounded-full bg-indigo-600"
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
              <h2 className="mb-4 text-sm font-semibold text-slate-900">
                File Size Distribution
              </h2>
              <div className="space-y-3">
                {sizeBuckets.map((b) => {
                  const pct =
                    files.length > 0
                      ? Math.round((b.count / files.length) * 100)
                      : 0;
                  return (
                    <div key={b.label} className="text-xs">
                      <div className="mb-1 flex justify-between">
                        <span className="font-medium text-slate-800">
                          {b.label}
                        </span>
                        <span className="text-slate-600">{b.count} file(s)</span>
                      </div>
                      <div className="h-2 overflow-hidden rounded-full bg-slate-100">
                        <div
                          className="h-full rounded-full bg-teal-600"
                          style={{ width: `${b.count > 0 ? pct : 0}%` }}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          </div>

          <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
            <h2 className="mb-4 text-sm font-semibold text-slate-900">
              Upload Activity Over Time
            </h2>
            <div className="flex items-end gap-3 overflow-x-auto pt-4">
              {uploadsByDay.map(([day, count]) => {
                const max = Math.max(...uploadsByDay.map((d) => d[1]), 1);
                const h = Math.max(16, Math.round((count / max) * 120));
                return (
                  <div key={day} className="flex flex-col items-center gap-1.5">
                    <span className="text-[10px] font-semibold text-slate-700">
                      {count}
                    </span>
                    <div
                      className="w-8 rounded-t-md bg-indigo-600"
                      style={{ height: `${h}px` }}
                    />
                    <span className="font-mono text-[10px] text-slate-500">
                      {day.slice(5)}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}
    </AppShell>
  );
}
