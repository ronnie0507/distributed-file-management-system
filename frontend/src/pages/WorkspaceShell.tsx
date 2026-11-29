import { LogOut, Shield, User as UserIcon } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";

interface WorkspaceShellProps {
  area: "admin" | "app";
}

/**
 * Minimal protected route destination for verifying role-based redirection
 * and sign-out behavior. Full application modules are intentionally excluded.
 */
export function WorkspaceShell({ area }: WorkspaceShellProps) {
  const { user, signOut } = useAuth();
  const navigate = useNavigate();

  const handleSignOut = async () => {
    await signOut();
    navigate("/login", { replace: true });
  };

  return (
    <main className="flex min-h-screen items-center justify-center bg-[#04060c] px-6 text-slate-100">
      <div className="dfms-glass w-full max-w-md rounded-2xl p-8">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-violet-400/25 bg-violet-500/10 text-violet-300">
            {area === "admin" ? (
              <Shield className="h-5 w-5" />
            ) : (
              <UserIcon className="h-5 w-5" />
            )}
          </div>
          <div>
            <p className="font-mono text-xs uppercase tracking-wider text-violet-300">
              {area === "admin" ? "/admin — Administrator" : "/app — Workspace"}
            </p>
            <h1 className="text-lg font-semibold text-white">
              DFMS Authenticated Session
            </h1>
          </div>
        </div>

        <div className="mt-6 space-y-2 rounded-xl border border-white/[0.08] bg-[#070b15]/80 p-4 text-xs">
          <div className="flex justify-between">
            <span className="text-slate-400">User</span>
            <span className="font-mono text-slate-200">{user?.username}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-400">Email</span>
            <span className="font-mono text-slate-200">{user?.email}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-400">Backend Role</span>
            <span className="rounded bg-violet-500/15 px-2 py-0.5 font-mono text-violet-300">
              {user?.role}
            </span>
          </div>
        </div>

        <button
          type="button"
          onClick={handleSignOut}
          className="mt-6 flex w-full items-center justify-center gap-2 rounded-xl border border-white/10 bg-white/[0.04] px-4 py-2.5 text-sm font-medium text-slate-200 transition-colors hover:bg-white/[0.08]"
        >
          <LogOut className="h-4 w-4" />
          <span>Sign Out</span>
        </button>
      </div>
    </main>
  );
}
