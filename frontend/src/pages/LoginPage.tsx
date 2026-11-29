import { useEffect } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft, Layers } from "lucide-react";
import { BrandShowcase } from "../components/BrandShowcase";
import { LoginFormPanel } from "../components/LoginFormPanel";
import { useAuth } from "../context/AuthContext";

export function LoginPage() {
  const { status, user, getRedirectPath } = useAuth();
  const navigate = useNavigate();

  useEffect(() => {
    if (status === "authenticated" && user) {
      navigate(getRedirectPath(user.role), { replace: true });
    }
  }, [status, user, getRedirectPath, navigate]);

  return (
    <main className="relative flex min-h-screen w-full flex-col bg-[#04060c] lg:flex-row">
      {/* Floating back-to-home bar */}
      <div className="absolute top-0 left-0 z-50 flex w-full items-center justify-between px-6 py-4 lg:px-10">
        <Link
          to="/"
          className="flex items-center gap-2.5 text-xs font-medium text-slate-400 transition-colors hover:text-white"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          <span>Back to Home</span>
        </Link>
        <Link to="/" className="flex items-center gap-2 lg:hidden">
          <Layers className="h-4 w-4 text-violet-300" />
          <span className="text-xs font-semibold tracking-[0.18em] text-white">
            DFMS
          </span>
        </Link>
      </div>

      <BrandShowcase />
      <LoginFormPanel />
    </main>
  );
}
