import { useState } from "react";
import { KeyRound, LogOut, Shield, User as UserIcon } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { AppShell } from "../../components/workspace/AppShell";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { requestPasswordReset } from "../../lib/firebase";

export function SettingsPage() {
  const { user, signOut } = useAuth();
  const { pushToast } = useToast();
  const navigate = useNavigate();
  const [sendingReset, setSendingReset] = useState(false);

  const handlePasswordReset = async () => {
    if (!user?.email) return;
    setSendingReset(true);
    try {
      await requestPasswordReset(user.email);
      pushToast("success", `Password reset email sent to ${user.email}.`);
    } catch {
      pushToast("error", "Unable to send password reset email.");
    } finally {
      setSendingReset(false);
    }
  };

  const handleSignOut = async () => {
    await signOut();
    navigate("/login", { replace: true });
  };

  return (
    <AppShell
      title="Profile & Settings"
      subtitle="Manage your DFMS account details, security, and active session."
    >
      <div className="settings-layout space-y-6">
        <div className="rounded-2xl border border-slate-200/80 bg-white p-6 shadow-xs">
          <div className="flex items-center gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600">
              <UserIcon className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-slate-900">
                {user?.username}
              </h2>
              <p className="text-xs text-slate-500">{user?.email}</p>
            </div>
          </div>

          <div className="mt-5 space-y-2.5 rounded-xl border border-slate-200 bg-slate-50/70 p-4 text-xs">
            <div className="flex flex-wrap justify-between gap-2">
              <span className="text-slate-500">User ID</span>
              <span className="font-mono text-slate-800">{user?.user_id}</span>
            </div>
            <div className="flex flex-wrap justify-between gap-2">
              <span className="text-slate-500">Server-Assigned Role</span>
              <span className="inline-flex items-center gap-1 rounded-full bg-indigo-50 px-2.5 py-0.5 font-semibold text-indigo-700">
                <Shield className="h-3 w-3" />
                {user?.role}
              </span>
            </div>
            <div className="flex flex-wrap justify-between gap-2">
              <span className="text-slate-500">Identity Provider</span>
              <span className="text-slate-800">Firebase Authentication</span>
            </div>
          </div>
        </div>

        <div className="rounded-2xl border border-slate-200/80 bg-white p-6 shadow-xs">
          <h2 className="text-sm font-semibold text-slate-900">
            Security & Session
          </h2>
          <p className="mt-1 text-xs text-slate-500">
            Access tokens are held strictly in memory and backed by an HttpOnly
            refresh session cookie.
          </p>

          <div className="mt-4 flex flex-wrap gap-3">
            <button
              type="button"
              disabled={sendingReset}
              onClick={() => void handlePasswordReset()}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-60"
            >
              <KeyRound className="h-3.5 w-3.5" />
              {sendingReset ? "Sending…" : "Send Password Reset Email"}
            </button>
            <button
              type="button"
              onClick={() => void handleSignOut()}
              className="inline-flex items-center gap-1.5 rounded-xl bg-rose-600 px-4 py-2 text-xs font-semibold text-white hover:bg-rose-700"
            >
              <LogOut className="h-3.5 w-3.5" />
              Sign Out
            </button>
          </div>
        </div>
      </div>
    </AppShell>
  );
}
