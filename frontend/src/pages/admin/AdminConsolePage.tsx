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
  getOperationsSummary,
  getAdmissionSnapshot,
  type AdmissionSnapshot,
  listIntegrityIssues,
  type IntegrityIssue,
  type OperationsSummary,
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

const FILE_PAGE_SIZE = 50;

export function AdminConsolePage() {
  const { accessToken } = useAuth();
  const { pushToast } = useToast();

  const [nodes, setNodes] = useState<StorageNodeHealth[]>([]);
  const [jobs, setJobs] = useState<ReplicationJobItem[]>([]);
  const [allFiles, setAllFiles] = useState<FileItem[]>([]);
  const [auditLogs, setAuditLogs] = useState<ActivityItem[]>([]);
  const [apiStatus, setApiStatus] = useState<string>("checking");
  const [fileSearch, setFileSearch] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [fileOffset, setFileOffset] = useState(0);
  const [fileTotal, setFileTotal] = useState(0);
  const [fileState, setFileState] = useState<"loading" | "ready" | "failed">("loading");
  const [telemetryFailed, setTelemetryFailed] = useState(false);
  const [admission, setAdmission] = useState<AdmissionSnapshot | null>(null);
  const [operations, setOperations] = useState<OperationsSummary | null>(null);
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
      const [readyRes, nodeRes, jobRes, summary, actRes, snapshot] = await Promise.all([
        checkBackendReadiness().catch(() => ({ status: "degraded", service: "backend" })),
        listNodeHealth(accessToken),
        listReplicationJobs(accessToken),
        getOperationsSummary(accessToken).catch(() => null),
        listActivity(accessToken, { limit: 25, scope: "all" }),
        getAdmissionSnapshot(accessToken).catch(() => null),
      ]);
      setTelemetryFailed(false);
      setApiStatus(readyRes.status);
      setNodes(nodeRes.storage_nodes);
      setJobs(jobRes.items);
      setOperations(summary);
      setAdmission(snapshot);
      setAuditLogs(actRes.items);
    } catch (err) {
      setTelemetryFailed(true);
      pushToast(
        "error",
        err instanceof Error ? err.message : "Failed to load admin telemetry.",
      );
    } finally {
      setLoading(false);
    }
  }, [accessToken, pushToast]);

  useEffect(() => {
    if (!accessToken) return;
    let active = true;
    const timer = window.setTimeout(() => {
      listFiles(accessToken, {
        limit: FILE_PAGE_SIZE,
        offset: fileOffset,
        q: fileSearch.trim() || undefined,
        sort_by: "created_at",
        sort_dir: "desc",
      }).then((result) => {
        if (!active) return;
        if (fileOffset > 0 && fileOffset >= result.total) {
          setFileOffset(0);
          return;
        }
        setAllFiles(result.items);
        setFileTotal(result.total);
        setFileState("ready");
      }).catch(() => {
        if (active) setFileState("failed");
      });
    }, fileSearch ? 300 : 0);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [accessToken, fileSearch, fileOffset, refresh]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const refreshDashboard = () => {
    setFileState("loading");
    setRefresh(revision => revision + 1);
    void loadAll();
  };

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
            aria-label="Refresh"
            disabled={loading}
            onClick={refreshDashboard}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw className={loading ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"} />
            <span className="hidden sm:inline">Refresh</span>
          </button>
          <button
            type="button"
            aria-label="Register Node"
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
          {telemetryFailed && (
            <p role="alert" className="rounded-xl bg-amber-50 p-4 text-sm text-amber-700">
              Cluster data could not be refreshed. Values may be missing or outdated. Select Refresh to retry.
            </p>
          )}
          {/* Top Cluster KPIs */}
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
              <div className="flex items-center justify-between text-xs text-slate-500">
                <span>Backend Readiness</span>
                <Shield className={apiStatus === "ready" && !telemetryFailed ? "h-4 w-4 text-emerald-600" : "h-4 w-4 text-amber-600"} />
              </div>
              <p className="mt-2 text-xl font-bold uppercase text-slate-900">
                {telemetryFailed ? "Unavailable" : apiStatus}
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
                {operations
                  ? `${operations.replication_jobs_dead} dead • ${operations.replication_jobs_retrying} retry`
                  : "Unavailable"}
              </p>
            </div>
          </div>

          {operations && (
            <dl className="grid grid-cols-2 gap-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs lg:grid-cols-5">
              {[
                ["Active jobs", operations.replication_jobs_active],
                ["Unpublished events", operations.outbox_waiting],
                ["Oldest overdue event", operations.outbox_oldest_due_lag_seconds === null
                  ? "None" : `${operations.outbox_oldest_due_lag_seconds}s`],
                ["Pending uploads", operations.pending_uploads],
                ["Corrupt replicas", operations.corrupt_replicas],
              ].map(([label, value]) => (
                <div key={label}>
                  <dt className="text-xs text-slate-500">{label}</dt>
                  <dd className={`mt-1 text-lg font-semibold tabular-nums ${
                    label === "Corrupt replicas" && operations.corrupt_replicas > 0
                      ? "text-rose-700" : "text-slate-900"
                  }`}>{value}</dd>
                </div>
              ))}
            </dl>
          )}

          <AdmissionPanel snapshot={admission} />

          {/* Storage Nodes */}
          <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
            <h2 className="mb-4 text-sm font-semibold text-slate-900">
              Storage Nodes
            </h2>
            <div className="grid gap-4 [grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr))]">
              {nodes.map((node) => {
                const pct = node.capacity_bytes && node.capacity_bytes > 0
                  ? (node.used_bytes / node.capacity_bytes) * 100 : null;
                const percentLabel = pct === null ? "" : pct > 0 && pct < 0.01
                  ? "<0.01%" : pct.toFixed(2) + "%";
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
                        ? ` of ${formatBytes(node.capacity_bytes)} · ${percentLabel}`
                        : ""}
                    </p>
                    {pct !== null && (
                      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-100"
                        role="meter" aria-label={node.node_name + " storage used"}
                        aria-valuenow={Math.min(100, pct)} aria-valuetext={percentLabel}>
                        <div className="h-full rounded-full bg-indigo-600"
                          style={{ width: Math.min(100, pct) + "%", minWidth: pct > 0 ? 2 : 0 }} />
                      </div>
                    )}
                    <CapacityTrend node={node} />
                    <p className="mt-2 text-[11px] text-slate-500">
                      Heartbeat: {formatRelativeDate(node.last_heartbeat_at)}
                    </p>
                  </div>
                );
              })}
            </div>
          </div>

          {accessToken && <IntegrityReport token={accessToken} refresh={refresh} />}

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
                  aria-label="Search all user files"
                  onChange={(e) => {
                    setFileState("loading");
                    setFileOffset(0);
                    setFileSearch(e.target.value);
                  }}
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
                  {fileState !== "ready" || !allFiles.length ? (
                    <tr><td className="py-5 text-center text-slate-500" colSpan={5} role="status">
                      {fileState === "loading" ? "Loading files…" : fileState === "failed"
                        ? "Unable to load files. Select Refresh to retry."
                        : fileSearch.trim() ? "No matching files." : "No files found."}
                    </td></tr>
                  ) : allFiles.map((f) => (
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
            {fileState === "ready" && fileTotal > 0 && (
              <div className="mt-4 flex flex-wrap items-center gap-4 text-xs text-slate-500">
                <span role="status">{fileOffset + 1}–{fileOffset + allFiles.length} of {fileTotal} files</span>
                {fileTotal > FILE_PAGE_SIZE && <>
                  <button className="text-indigo-700 disabled:text-slate-400" disabled={!fileOffset}
                    onClick={() => { setFileState("loading"); setFileOffset(fileOffset - FILE_PAGE_SIZE); }}>
                    Previous files
                  </button>
                  <button className="text-indigo-700 disabled:text-slate-400" disabled={fileOffset + FILE_PAGE_SIZE >= fileTotal}
                    onClick={() => { setFileState("loading"); setFileOffset(fileOffset + FILE_PAGE_SIZE); }}>
                    Next files
                  </button>
                </>}
              </div>
            )}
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

      {accessToken && <AccountManagement accessToken={accessToken} refresh={refresh} />}
      <FileDetailsDrawer
        fileId={detailFileId}
        onRestored={refreshDashboard}
        onClose={() => setDetailFileId(null)}
      />
    </AppShell>
  );
}


function CapacityTrend({ node }: { node: StorageNodeHealth }) {
  const rate = node.usage_growth_bytes_per_day;
  const seconds = node.estimated_seconds_to_full;
  const eta = seconds == null ? "" : seconds === 0 ? "At capacity"
    : seconds < 3600 ? "Full in under an hour"
    : seconds < 86400 ? `Full in about ${Math.ceil(seconds / 3600)} h`
    : `Full in about ${Math.ceil(seconds / 86400)} days`;
  return (
    <p className="mt-2 text-xs text-slate-600" title={`${node.capacity_sample_count} usage readings`}>
      {rate == null ? "Growth estimate unavailable" :
        `${rate < 0 ? "−" : rate > 0 ? "+" : ""}${formatBytes(Math.round(Math.abs(rate)))}/day`}
      {eta && <span className={seconds != null && seconds <= 86400 ? "font-semibold text-amber-800" : ""}> · {eta}</span>}
    </p>
  );
}

function IntegrityReport({ token, refresh }: { token: string; refresh: number }) {
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const [issues, setIssues] = useState<IntegrityIssue[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!open) return;
    let active = true;
    setFailed(false);
    setIssues(null);
    listIntegrityIssues(token, offset).then(rows => {
      if (active) setIssues(rows);
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [open, offset, refresh, token]);
  return (
    <details className="rounded-2xl border bg-white p-5 text-xs text-slate-600"
      onToggle={event => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer text-sm font-semibold text-slate-900">File integrity report</summary>
      <p className="my-3">Versions below their replica target or flagged as corrupt or missing, including Trash. Counts use stored verification records, not a live scan.</p>
      {failed ? <p role="alert">Report unavailable. Refresh to retry.</p>
        : !issues ? <p role="status">Loading versions…</p>
        : issues.length === 0 ? <p>{offset ? "No more results." : "No flagged versions."}</p>
        : issues.slice(0, 10).map(row => (
          <div className="flex flex-wrap justify-between gap-2 border-t border-slate-200 py-3" key={row.file_id + "/" + row.version_number}>
            <div className="min-w-0">
              <p className="break-all font-medium text-slate-900">{row.filename} · v{row.version_number}{row.in_trash && " · Trash"}</p>
              <code className="break-all text-[11px]">{row.file_id}</code>
            </div>
            <div className={row.verified === 0 ? "text-rose-700" : "text-amber-800"}>
              {row.verified}/{row.required} verified · {row.damaged} corrupt or missing
            </div>
          </div>
        ))}
      <div className="mt-3 flex gap-5 font-semibold text-indigo-700">
        {offset > 0 && <button onClick={() => setOffset(offset - 10)}>Previous</button>}
        {issues && issues.length > 10 && <button onClick={() => setOffset(offset + 10)}>Next</button>}
      </div>
    </details>
  );
}


function AdmissionPanel({ snapshot }: { snapshot: AdmissionSnapshot | null }) {
  const blocked = snapshot?.decisions.filter(item => item.outcome !== "admitted") ?? [];
  const admitted = snapshot?.decisions.reduce((n, item) =>
    item.outcome === "admitted" ? n + item.count : n, 0);
  return (
    <section className="rounded-2xl border bg-white p-5 text-xs text-slate-600">
      <h2 className="text-sm font-semibold text-slate-900">Request admission</h2>
      {!snapshot ? <p role="status" className="mt-2">Admission metrics unavailable.</p> : (
        <>
          <p className="mt-1">Counts since this API process started. Transfer slots show current usage.</p>
          <div className="mt-3 flex flex-wrap gap-x-6 gap-y-2 tabular-nums">
            <span>{admitted?.toLocaleString()} admitted</span>
            {snapshot.transfer_slots.map(slot => (
              <span key={slot.transfer}>{slot.active} / {slot.limit} {slot.transfer} slots in use</span>
            ))}
          </div>
          <details className="mt-3 border-t border-slate-200 pt-3">
            <summary className="cursor-pointer font-semibold text-indigo-700">
              {blocked.reduce((n, item) => n + item.count, 0).toLocaleString()} rejected requests
            </summary>
            {blocked.length === 0 && <p className="mt-2">No admission rejections recorded.</p>}
            {blocked.map(item => (
              <div key={item.policy + "/" + item.outcome} className="mt-2 flex justify-between gap-2">
                <span>{item.policy} · {item.outcome.replaceAll("_", " ")}</span>
                <strong>{item.count.toLocaleString()}</strong>
              </div>
            ))}
          </details>
        </>
      )}
    </section>
  );
}
