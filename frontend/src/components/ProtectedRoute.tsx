import type { ReactNode } from "react";
import { Loader2 } from "lucide-react";
import { Navigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";

interface ProtectedRouteProps {
  children: ReactNode;
  requireAdmin?: boolean;
}

export function ProtectedRoute({
  children,
  requireAdmin = false,
}: ProtectedRouteProps) {
  const { status, user, getRedirectPath } = useAuth();

  if (status === "initializing") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#04060c] text-slate-300">
        <div className="flex items-center gap-3 text-sm">
          <Loader2 className="h-5 w-5 animate-spin text-violet-400" />
          <span>Verifying session…</span>
        </div>
      </div>
    );
  }

  if (status !== "authenticated" || !user) {
    return <Navigate to="/login" replace />;
  }

  if (requireAdmin && user.role !== "admin") {
    return <Navigate to={getRedirectPath(user.role)} replace />;
  }

  return <>{children}</>;
}
