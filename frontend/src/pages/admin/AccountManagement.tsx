import { useEffect, useState } from "react";
import { useToast } from "../../context/ToastContext";
import { listManagedAccounts, updateManagedAccount, type ManagedAccount } from "../../lib/api";

const PAGE_SIZE = 25;

export function AccountManagement({ accessToken, refresh }: { accessToken: string; refresh: number }) {
  const { pushToast } = useToast();
  const [accounts, setAccounts] = useState<ManagedAccount[]>([]);
  const [total, setTotal] = useState(0);
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    const timer = setTimeout(() => {
      setLoading(true);
      setError(null);
      void listManagedAccounts(accessToken, search, offset)
        .then(({ items, total: count }) => {
          if (active) {
            setAccounts(items);
            setTotal(count);
          }
        })
        .catch((err: unknown) => {
          if (active) setError(err instanceof Error ? err.message : "Unable to load accounts.");
        })
        .finally(() => { if (active) setLoading(false); });
    }, 250);
    return () => { active = false; clearTimeout(timer); };
  }, [accessToken, search, offset, refresh]);

  async function update(account: ManagedAccount, changes: Parameters<typeof updateManagedAccount>[2]) {
    setBusy(account.user_id);
    try {
      const updated = await updateManagedAccount(accessToken, account.user_id, changes);
      setAccounts((previous) => previous.map((entry) => entry.user_id === updated.user_id ? updated : entry));
      pushToast("success", changes.revoke_sessions ? "Active DFMS sessions revoked." : "Account updated.");
    } catch (err) {
      pushToast("error", err instanceof Error ? err.message : "Unable to update account.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="mt-6 rounded-2xl border border-slate-200 bg-white p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="font-semibold text-slate-900">User management {!loading && !error && <span className="text-xs text-slate-500">({total})</span>}</h2>
        <input
          aria-label="Search users"
          placeholder="Search users"
          className="rounded-lg border border-slate-200 px-3 py-2 text-sm"
          value={search}
          onChange={(event) => { setLoading(true); setSearch(event.currentTarget.value); setOffset(0); }}
        />
      </div>
      {error && <p role="alert" className="mt-3 text-sm text-rose-700">{error}</p>}
      {loading && <p role="status" className="mt-3 text-sm text-slate-500">Loading accounts…</p>}
      <ul className="mt-3 divide-y divide-slate-100">
        {!loading && !error && accounts.map((account) => (
          <li key={account.user_id} className="flex flex-wrap items-center gap-3 py-3 text-sm">
            <div className="min-w-48 flex-1 break-all">
              <p className="font-medium text-slate-900">{account.username}</p>
              <p className="text-xs text-slate-500">{account.email}{account.suspended_at ? " · Suspended" : ""}</p>
            </div>
            {account.role === "admin" ? <span>Administrator</span> : (
              <>
                <select
                  aria-label={`Role for ${account.username}`}
                  className="rounded-md border border-slate-200 p-1.5"
                  value={account.role}
                  disabled={busy !== null}
                  onChange={(event) => {
                    const role = event.currentTarget.value;
                    if (role === "viewer" || role === "editor" || role === "manager") void update(account, { role });
                  }}
                >
                  <option value="viewer">Viewer</option>
                  <option value="editor">Editor</option>
                  <option value="manager">Manager</option>
                </select>
                <button type="button" className="text-indigo-700" disabled={busy !== null} onClick={() => void update(account, { suspended: !account.suspended_at })}>
                  {account.suspended_at ? "Reinstate" : "Suspend"}
                </button>
                <button type="button" className="text-indigo-700" disabled={busy !== null} onClick={() => void update(account, { revoke_sessions: true })}>
                  Revoke sessions
                </button>
              </>
            )}
          </li>
        ))}
      </ul>
      {!loading && !error && total === 0 && <p className="mt-2 text-sm text-slate-500">No accounts found.</p>}
      {!loading && !error && total > PAGE_SIZE && (
        <div className="mt-3 flex gap-4 text-sm">
          <button type="button" className="text-indigo-700 disabled:text-slate-400" disabled={!offset} onClick={() => setOffset(offset - PAGE_SIZE)}>Previous</button>
          <button type="button" className="text-indigo-700 disabled:text-slate-400" disabled={offset + PAGE_SIZE >= total} onClick={() => setOffset(offset + PAGE_SIZE)}>Next</button>
        </div>
      )}
    </section>
  );
}
