import { AccountManagement } from "./AccountManagement";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  Activity,
  Download,
  HardDrive,
  Loader2,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Server,
  Shield,
} from "lucide-react";
import { AppShell } from "../../components/workspace/AppShell";
import { FileDetailsDrawer } from "../../components/workspace/FileDetailsDrawer";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import {
  checkBackendReadiness,
  downloadFileBlob,
  listActivity,
  listFiles,
  listNodeHealth,
  listReplicationJobs,
  registerStorageNode,
  retryReplicationJob,
} from "../../lib/api";
import { formatBytes, formatDateTime, formatRelativeDate } from "../../lib/format";
import type {
  ActivityItem,
  FileItem,
  ReplicationJobItem,
  StorageNodeHealth,
} from "../../types/dfms";

export function AdminConsolePage() {
  const { accessToken } = useAuth();
  const { pushToast } = useToast();

  const [nodes, setNodes] = useState<StorageNodeHealth[]>([]);
  const [jobs, setJobs] = useState<ReplicationJobItem[]>([]);
  const [allFiles, setAllFiles] = useState<FileItem[]>([]);
  const [auditLogs, setAuditLogs] = useState<ActivityItem[]>([]);
  const [apiStatus, setApiStatus] = useState<string>("checking");
  const [fileSearch, setFileSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [detailFileId, setDetailFileId] = useState<string | null>(null);

  const [registerOpen, setRegisterOpen] = useState(false);
  const [nodeName, setNodeName] = useState("");
  const [nodeAddress, setNodeAddress] = useState("");
  const [capacityGb, setCapacityGb] = useState("10");

  const loadAll = useCallback(async () => {
    if (!accessToken) return;
    setLoading(true);
    try {
      const [readyRes, nodeRes, jobRes, fileRes, actRes] = await Promise.all([
        checkBackendReadiness().catch(() => ({ status: "degraded", service: "backend" })),
        listNodeHealth(accessToken),
        listReplicationJobs(accessToken),
        listFiles(accessToken, {
          limit: 50,
          q: fileSearch.trim() || undefined,
          sort_by: "created_at",
          sort_dir: "desc",
        }),
        listActivity(accessToken, { limit: 25, scope: "all" }),
      ]);
      setApiStatus(readyRes.status);
      setNodes(nodeRes.storage_nodes);
      setJobs(jobRes.items);
      setAllFiles(fileRes.items);
      setAuditLogs(actRes.items);
    } catch (err) {
      pushToast(
        "error",
        err instanceof Error ? err.message : "Failed to load admin telemetry.",
      );
    } finally {
      setLoading(false);
    }
  }, [accessToken, fileSearch, pushToast]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const totalCapacity = nodes.reduce((s, n) => s + (n.capacity_bytes ?? 0), 0);
  const totalUsed = nodes.reduce((s, n) => s + (n.used_bytes ?? 0), 0);

  const handleRetryJob = async (jobId: string) => {
    if (!accessToken) return;
    try {
      await retryReplicationJob(accessToken, jobId);
      pushToast("success", "Replication job queued for retry.");
      void loadAll();
    } catch (err) {
      pushToast(
        "error",
        err instanceof Error ? err.message : "Unable to retry job.",
      );
    }
  };

  const handleRegisterNode = async (e: FormEvent) => {
    e.preventDefault();
    if (!accessToken || !nodeName.trim() || !nodeAddress.trim()) return;
    try {
      const cap = Number(capacityGb);
      await registerStorageNode(accessToken, {
        node_name: nodeName.trim(),
        node_address: nodeAddress.trim(),
        capacity_bytes:
          Number.isFinite(cap) && cap > 0 ? cap * 1024 * 1024 * 1024 : null,
      });
      setRegisterOpen(false);
      setNodeName("");
      setNodeAddress("");
      pushToast("success", "Storage node registered.");
      void loadAll();
    } catch (err) {
      pushToast(
        "error",
        err instanceof Error ? err.message : "Node registration failed.",
      );
    }
  };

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
      title="Administrator Control Center"
      subtitle="Cluster storage health, replication jobs, global user files, and audit logs."
      actions={
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void loadAll()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Refresh</span>
          </button>
          <button
            type="button"
            onClick={() => setRegisterOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <Plus className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Register Node</span>
          </button>
        </div>
      }
    >
      {loading && nodes.length === 0 ? (
        <div className="flex justify-center py-20">
          <Loader2 className="h-6 w-6 animate-spin text-indigo-600" />
        </div>
      ) : (
        <div className="space-y-6">
          {/* Top Cluster KPIs */}
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
              <div className="flex items-center justify-between text-xs text-slate-500">
                <span>Backend Readiness</span>
                <Shield className="h-4 w-4 text-emerald-600" />
              </div>
              <p className="mt-2 text-xl font-bold uppercase text-slate-900">
                {apiStatus}
              </p>
            </div>
            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
              <div className="flex items-center justify-between text-xs text-slate-500">
                <span>Storage Nodes</span>
                <Server className="h-4 w-4 text-indigo-600" />
              </div>
              <p className="mt-2 text-xl font-bold text-slate-900">
                {nodes.filter((n) => n.status === "healthy").length} /{" "}
                {nodes.length} healthy
              </p>
            </div>
            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
              <div className="flex items-center justify-between text-xs text-slate-500">
                <span>Cluster Storage Used</span>
                <HardDrive className="h-4 w-4 text-teal-600" />
              </div>
              <p className="mt-2 text-xl font-bold text-slate-900">
                {formatBytes(totalUsed)}
                {totalCapacity > 0 ? ` / ${formatBytes(totalCapacity)}` : ""}
              </p>
            </div>
            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
              <div className="flex items-center justify-between text-xs text-slate-500">
                <span>Dead / Retry Jobs</span>
                <Activity className="h-4 w-4 text-amber-600" />
              </div>
              <p className="mt-2 text-xl font-bold text-slate-900">
                {jobs.filter((j) => j.status === "DEAD").length} dead •{" "}
                {jobs.filter((j) => j.status === "RETRY").length} retry
              </p>
            </div>
          </div>

          {/* Storage Nodes */}
          <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
            <h2 className="mb-4 text-sm font-semibold text-slate-900">
              Storage Nodes
            </h2>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {nodes.map((node) => {
                const pct =
                  node.capacity_bytes && node.capacity_bytes > 0
                    ? Math.min(
                        100,
                        Math.round((node.used_bytes / node.capacity_bytes) * 100),
                      )
                    : 0;
                return (
                  <div
                    key={node.node_id}
                    className="rounded-xl border border-slate-200 p-4 text-xs"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-mono font-semibold text-slate-900">
                        {node.node_name}
                      </span>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${
                          node.status === "healthy"
                            ? "bg-emerald-50 text-emerald-700"
                            : "bg-rose-50 text-rose-700"
                        }`}
                      >
                        {node.status}
                      </span>
                    </div>
                    <p className="mt-2 text-slate-500">
                      Used: {formatBytes(node.used_bytes)}
                      {node.capacity_bytes
                        ? ` of ${formatBytes(node.capacity_bytes)}`
                        : ""}
                    </p>
                    <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-100">
                      <div
                        className="h-full rounded-full bg-indigo-600"
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                    <p className="mt-2 text-[11px] text-slate-400">
                      Heartbeat: {formatRelativeDate(node.last_heartbeat_at)}
                    </p>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Global User Files Search */}
          <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
            <div className="mb-4 flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
              <h2 className="text-sm font-semibold text-slate-900">
                All User Files
              </h2>
              <div className="relative w-full sm:w-72">
                <Search className="pointer-events-none absolute top-2.5 left-3 h-3.5 w-3.5 text-slate-400" />
                <input
                  type="search"
                  value={fileSearch}
                  onChange={(e) => setFileSearch(e.target.value)}
                  placeholder="Search filename, user, or email…"
                  className="w-full rounded-xl border border-slate-200 py-1.5 pr-3 pl-9 text-xs outline-none focus:border-indigo-500"
                />
              </div>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-200 text-[11px] font-semibold text-slate-500">
                  <tr>
                    <th className="py-2.5 pr-4">File</th>
                    <th className="py-2.5 pr-4">Owner</th>
                    <th className="py-2.5 pr-4">Size</th>
                    <th className="py-2.5 pr-4">Availability</th>
                    <th className="py-2.5 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {allFiles.map((f) => (
                    <tr key={f.file_id} className="hover:bg-slate-50/80">
                      <td className="py-2.5 pr-4 font-medium text-slate-900">
                        <button
                          type="button"
                          onClick={() => setDetailFileId(f.file_id)}
                          className="hover:text-indigo-600"
                        >
                          {f.filename}
                        </button>
                      </td>
                      <td className="py-2.5 pr-4 text-slate-600">
                        {f.owner_username} ({f.owner_email})
                      </td>
                      <td className="py-2.5 pr-4 text-slate-600">
                        {formatBytes(f.file_size)}
                      </td>
                      <td className="py-2.5 pr-4">
                        <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-700">
                          {f.availability_state}
                        </span>
                      </td>
                      <td className="py-2.5 text-right">
                        <button
                          type="button"
                          onClick={() => void handleDownload(f)}
                          title="Download"
                          className="rounded p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                        >
                          <Download className="h-3.5 w-3.5" />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Replication Jobs & Global Audit */}
          <div className="grid gap-6 lg:grid-cols-2">
            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
              <h2 className="mb-3 text-sm font-semibold text-slate-900">
                Replication & Cleanup Jobs
              </h2>
              {jobs.length === 0 ? (
                <p className="text-xs text-slate-500">No jobs recorded.</p>
              ) : (
                <div className="max-h-72 space-y-2 overflow-y-auto">
                  {jobs.map((job) => (
                    <div
                      key={job.job_id}
                      className="flex items-center justify-between rounded-xl border border-slate-200 px-3.5 py-2.5 text-xs"
                    >
                      <div className="min-w-0">
                        <p className="font-mono font-medium text-slate-900">
                          {job.job_type} • {job.status}
                        </p>
                        <p className="truncate text-[11px] text-slate-500">
                          Attempts {job.attempt_count}/{job.max_attempts}
                          {job.last_error ? ` • ${job.last_error}` : ""}
                        </p>
                      </div>
                      {job.status === "DEAD" && (
                        <button
                          type="button"
                          onClick={() => void handleRetryJob(job.job_id)}
                          className="inline-flex items-center gap-1 rounded-lg bg-indigo-50 px-2.5 py-1 text-[11px] font-semibold text-indigo-700 hover:bg-indigo-100"
                        >
                          <RotateCcw className="h-3 w-3" /> Retry
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
              <h2 className="mb-3 text-sm font-semibold text-slate-900">
                Global Audit Stream
              </h2>
              <div className="max-h-72 divide-y divide-slate-100 overflow-y-auto">
                {auditLogs.map((log) => (
                  <div key={log.audit_id} className="py-2 text-xs">
                    <div className="flex justify-between gap-2">
                      <span className="font-medium text-slate-900">
                        {log.action.replaceAll("_", " ")}
                      </span>
                      <span className="font-mono text-[10px] text-slate-400">
                        {formatDateTime(log.created_at)}
                      </span>
                    </div>
                    <p className="text-[11px] text-slate-500">
                      Actor: {log.actor_email ?? "system"}
                    </p>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Register Node Modal */}
      {registerOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <form
            onSubmit={handleRegisterNode}
            className="w-full max-w-sm space-y-3 rounded-2xl border border-slate-200 bg-white p-6 shadow-xl"
          >
            <h2 className="text-sm font-semibold text-slate-900">
              Register Storage Node
            </h2>
            <input
              type="text"
              required
              placeholder="Node name (e.g. node-4)"
              value={nodeName}
              onChange={(e) => setNodeName(e.target.value)}
              className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs outline-none focus:border-indigo-500"
            />
            <input
              type="text"
              required
              placeholder="Node address (e.g. node-4:9000)"
              value={nodeAddress}
              onChange={(e) => setNodeAddress(e.target.value)}
              className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs outline-none focus:border-indigo-500"
            />
            <input
              type="number"
              min="1"
              placeholder="Capacity (GB)"
              value={capacityGb}
              onChange={(e) => setCapacityGb(e.target.value)}
              className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs outline-none focus:border-indigo-500"
            />
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setRegisterOpen(false)}
                className="rounded-lg px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-100"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
              >
                Register
              </button>
            </div>
          </form>
        </div>
      )}

      {accessToken && <AccountManagement accessToken={accessToken} />}
      <FileDetailsDrawer
        fileId={detailFileId}
        onClose={() => setDetailFileId(null)}
      />
    </AppShell>
  );
}
