import { useEffect, useState, type FormEvent } from "react";
import { Loader2, Trash2, UserPlus, X } from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import {
  listFilePermissions,
  revokeFilePermission,
  shareFile,
} from "../../lib/api";
import { formatDateTime } from "../../lib/format";
import type { FileItem, PermissionItem } from "../../types/dfms";

export function ShareModal({
  file,
  onClose,
}: {
  file: FileItem | null;
  onClose: () => void;
}) {
  const { accessToken } = useAuth();
  const { pushToast } = useToast();

  const [permissions, setPermissions] = useState<PermissionItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<"viewer" | "editor">("viewer");
  const [expiresAt, setExpiresAt] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!file || !accessToken) return;
    let active = true;
    setLoading(true);
    setError(null);
    listFilePermissions(accessToken, file.file_id)
      .then((res) => {
        if (active) setPermissions(res.items);
      })
      .catch((err) => {
        if (active) {
          setError(
            err instanceof Error ? err.message : "Failed to load permissions.",
          );
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [file, accessToken]);

  if (!file) return null;

  const handleShare = async (e: FormEvent) => {
    e.preventDefault();
    if (!accessToken || !email.trim()) return;
    setSubmitting(true);
    setError(null);
    try {
      const created = await shareFile(accessToken, file.file_id, {
        email: email.trim(),
        role,
        expires_at: expiresAt ? new Date(expiresAt).toISOString() : null,
      });
      setPermissions((prev) => [
        created,
        ...prev.filter((p) => p.user_id !== created.user_id),
      ]);
      setEmail("");
      setExpiresAt("");
      pushToast("success", `Shared ${file.filename} with ${created.email}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to share file.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleRevoke = async (targetUserId: string, targetEmail: string) => {
    if (!accessToken) return;
    try {
      await revokeFilePermission(accessToken, file.file_id, targetUserId);
      setPermissions((prev) => prev.filter((p) => p.user_id !== targetUserId));
      pushToast("info", `Revoked access for ${targetEmail}`);
    } catch (err) {
      pushToast(
        "error",
        err instanceof Error ? err.message : "Failed to revoke access.",
      );
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={`Share ${file.filename}`}
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs"
    >
      <div className="w-full max-w-lg rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-200 pb-3">
          <div className="min-w-0">
            <h2 className="truncate text-sm font-semibold text-slate-900">
              Share "{file.filename}"
            </h2>
            <p className="text-xs text-slate-500">
              Grant role-scoped access to registered DFMS users.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close share dialog"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleShare} className="mt-4 space-y-3">
          {error && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
              {error}
            </div>
          )}
          <div className="flex flex-col gap-2 sm:flex-row">
            <input
              type="email"
              required
              placeholder="colleague@example.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="flex-1 rounded-lg border border-slate-200 px-3 py-2 text-xs text-slate-900 outline-none focus:border-indigo-500"
            />
            <select
              value={role}
              onChange={(e) => setRole(e.target.value as "viewer" | "editor")}
              aria-label="Permission role"
              className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-800 outline-none focus:border-indigo-500"
            >
              <option value="viewer">Viewer (Read & Download)</option>
              <option value="editor">Editor (Read, Rename)</option>
            </select>
          </div>

          <div className="flex flex-col items-stretch justify-between gap-2 sm:flex-row sm:items-center">
            <label className="flex items-center gap-2 text-xs text-slate-500">
              <span>Expires (optional):</span>
              <input
                type="datetime-local"
                value={expiresAt}
                onChange={(e) => setExpiresAt(e.target.value)}
                className="rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-slate-800 outline-none focus:border-indigo-500"
              />
            </label>
            <button
              type="submit"
              disabled={submitting}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-60"
            >
              {submitting ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <UserPlus className="h-3.5 w-3.5" />
              )}
              Grant Access
            </button>
          </div>
        </form>

        <div className="mt-6">
          <h3 className="text-xs font-semibold text-slate-700">
            People with access
          </h3>
          {loading ? (
            <div className="flex justify-center py-6">
              <Loader2 className="h-5 w-5 animate-spin text-indigo-600" />
            </div>
          ) : permissions.length === 0 ? (
            <p className="mt-2 rounded-xl border border-slate-200 bg-slate-50 p-4 text-center text-xs text-slate-500">
              Not shared with anyone yet.
            </p>
          ) : (
            <div className="mt-2 max-h-56 space-y-2 overflow-y-auto">
              {permissions.map((perm) => (
                <div
                  key={perm.permission_id}
                  className="flex items-center justify-between rounded-xl border border-slate-200 px-3.5 py-2.5 text-xs"
                >
                  <div className="min-w-0">
                    <p className="truncate font-medium text-slate-900">
                      {perm.username}{" "}
                      <span className="font-normal text-slate-500">
                        ({perm.email})
                      </span>
                    </p>
                    <p className="text-[11px] text-slate-500">
                      Role: <span className="font-medium">{perm.role}</span>
                      {perm.expires_at
                        ? ` • Expires ${formatDateTime(perm.expires_at)}`
                        : ""}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => handleRevoke(perm.user_id, perm.email)}
                    aria-label={`Revoke access for ${perm.email}`}
                    className="rounded-lg p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
