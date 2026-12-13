import { useEffect, useState } from "react";
import {
  CheckCircle2,
  HardDrive,
  History,
  Loader2,
  Server,
  Shield,
  X,
} from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import { getFileDetail, listFileVersions } from "../../lib/api";
import { formatBytes, formatDateTime, getEffectiveMime } from "../../lib/format";
import type { FileDetail, FileVersionItem } from "../../types/dfms";

export function FileDetailsDrawer({
  fileId,
  onClose,
}: {
  fileId: string | null;
  onClose: () => void;
}) {
  const { accessToken } = useAuth();
  const [detail, setDetail] = useState<FileDetail | null>(null);
  const [versions, setVersions] = useState<FileVersionItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!fileId || !accessToken) return;
    let active = true;
    setLoading(true);
    setError(null);

    Promise.all([
      getFileDetail(accessToken, fileId),
      listFileVersions(accessToken, fileId),
    ])
      .then(([d, v]) => {
        if (!active) return;
        setDetail(d);
        setVersions(v.items);
      })
      .catch((err) => {
        if (active) {
          setError(
            err instanceof Error ? err.message : "Failed to load file metadata.",
          );
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [fileId, accessToken]);

  if (!fileId) return null;

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/30 backdrop-blur-xs">
      <div className="flex h-full w-full max-w-md flex-col border-l border-slate-200 bg-white shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
          <h2 className="text-sm font-semibold text-slate-900">
            File Metadata & Storage
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close details"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-6 overflow-y-auto p-5">
          {loading ? (
            <div className="flex items-center justify-center py-12 text-slate-500">
              <Loader2 className="h-5 w-5 animate-spin text-indigo-600" />
            </div>
          ) : error ? (
            <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-800">
              {error}
            </div>
          ) : detail ? (
            <>
              <div>
                <p className="text-xs font-medium text-slate-400">FILENAME</p>
                <p className="mt-1 break-all text-sm font-semibold text-slate-900">
                  {detail.filename}
                </p>
              </div>

              {/* Core Metadata */}
              <div className="space-y-2.5 rounded-xl border border-slate-200 bg-slate-50/70 p-4 text-xs">
                <div className="flex justify-between gap-4">
                  <span className="text-slate-500">File ID</span>
                  <span className="truncate font-mono text-slate-800">
                    {detail.file_id}
                  </span>
                </div>
                <div className="flex justify-between gap-4">
                  <span className="text-slate-500">Size</span>
                  <span className="font-medium text-slate-900">
                    {formatBytes(detail.file_size)}
                  </span>
                </div>
                <div className="flex justify-between gap-4">
                  <span className="text-slate-500">MIME Type</span>
                  <span className="font-mono text-slate-800">
                    {getEffectiveMime(detail.mime_type, detail.filename)}
                  </span>
                </div>
                <div className="flex justify-between gap-4">
                  <span className="text-slate-500">Owner</span>
                  <span className="text-slate-800">
                    {detail.owner_username ?? detail.owner_email ?? "—"}
                  </span>
                </div>
                <div className="flex justify-between gap-4">
                  <span className="text-slate-500">Created</span>
                  <span className="text-slate-800">
                    {formatDateTime(detail.created_at)}
                  </span>
                </div>
                <div className="flex justify-between gap-4">
                  <span className="text-slate-500">Modified</span>
                  <span className="text-slate-800">
                    {formatDateTime(detail.updated_at)}
                  </span>
                </div>
              </div>

              {/* Integrity & Availability */}
              <div>
                <h3 className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-slate-700">
                  <Shield className="h-3.5 w-3.5 text-indigo-600" />
                  Cryptographic Integrity
                </h3>
                <div className="rounded-xl border border-slate-200 p-3.5 text-xs">
                  <div className="flex items-center justify-between">
                    <span className="text-slate-500">Availability</span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                        detail.availability_state === "AVAILABLE"
                          ? "bg-emerald-50 text-emerald-700"
                          : detail.availability_state === "DEGRADED"
                            ? "bg-amber-50 text-amber-700"
                            : "bg-rose-50 text-rose-700"
                      }`}
                    >
                      {detail.availability_state}
                    </span>
                  </div>
                  <p className="mt-2.5 text-[11px] text-slate-500">SHA-256 Digest</p>
                  <p className="mt-0.5 break-all font-mono text-[11px] text-slate-700">
                    {detail.checksum}
                  </p>
                </div>
              </div>

              {/* Distributed Replicas */}
              <div>
                <h3 className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-slate-700">
                  <Server className="h-3.5 w-3.5 text-teal-600" />
                  Distributed Replicas ({detail.replicas.length}/
                  {detail.replication_factor})
                </h3>
                {detail.replicas.length === 0 ? (
                  <p className="rounded-xl border border-slate-200 p-3 text-xs text-slate-500">
                    Replication in progress.
                  </p>
                ) : (
                  <div className="space-y-2">
                    {detail.replicas.map((rep) => (
                      <div
                        key={rep.replica_id}
                        className="flex items-center justify-between rounded-xl border border-slate-200 px-3.5 py-2.5 text-xs"
                      >
                        <div className="flex items-center gap-2">
                          <HardDrive className="h-3.5 w-3.5 text-slate-400" />
                          <span className="font-mono font-medium text-slate-800">
                            {rep.node_name}
                          </span>
                        </div>
                        <span className="inline-flex items-center gap-1 text-[11px] font-medium text-emerald-700">
                          <CheckCircle2 className="h-3 w-3" />
                          {rep.status}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Versions */}
              <div>
                <h3 className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-slate-700">
                  <History className="h-3.5 w-3.5 text-slate-500" />
                  Versions ({versions.length})
                </h3>
                <div className="space-y-2">
                  {versions.map((v) => (
                    <div
                      key={v.version_id}
                      className="flex items-center justify-between rounded-xl border border-slate-200 px-3.5 py-2 text-xs"
                    >
                      <span className="font-medium text-slate-800">
                        v{v.version_number}
                      </span>
                      <span className="text-slate-500">
                        {formatBytes(v.file_size)} • {formatDateTime(v.created_at)}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}
