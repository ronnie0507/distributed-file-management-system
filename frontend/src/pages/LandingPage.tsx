import { motion, useReducedMotion } from "framer-motion";
import {
  Activity,
  ArrowRight,
  Database,
  FileCheck2,
  FolderLock,
  History,
  Layers,
  Lock,
  Search,
  Server,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { Link } from "react-router-dom";
import { DistributedNetworkCanvas } from "../components/DistributedNetworkCanvas";
import { useAuth } from "../context/AuthContext";

const FEATURES = [
  {
    icon: Server,
    tag: "REPLICATION",
    title: "3x Distributed Storage",
    description:
      "Uploads are automatically placed across healthy storage nodes with background replication workers ensuring continuous availability.",
  },
  {
    icon: FileCheck2,
    tag: "INTEGRITY",
    title: "SHA-256 Verified",
    description:
      "Every file and replica is cryptographically hashed and verified on ingest, replication, and download to prevent silent corruption.",
  },
  {
    icon: History,
    tag: "VERSIONING",
    title: "Immutable Version Control",
    description:
      "Track every revision with automatic version numbering and instant point-in-time restoration without overwriting history.",
  },
  {
    icon: FolderLock,
    tag: "ISOLATION",
    title: "Private User Workspaces",
    description:
      "Each account operates in an isolated workspace where personal files, metadata, and sharing permissions remain strictly scoped.",
  },
  {
    icon: Search,
    tag: "GOVERNANCE",
    title: "Admin Global Search",
    description:
      "Authorized administrators can search, inspect, and access files across all user accounts alongside live cluster node health.",
  },
  {
    icon: Activity,
    tag: "OBSERVABILITY",
    title: "Audit Logs & Rate Protection",
    description:
      "Every authentication, upload, download, and admin action is recorded in a tamper-evident audit log with Redis rate limiting.",
  },
];

const WORKFLOW_STEPS = [
  {
    step: "01",
    title: "Create Your Account",
    description:
      "Sign up in seconds through our unified Firebase gateway. Your DFMS workspace and permissions are provisioned server-side.",
  },
  {
    step: "02",
    title: "Upload & Replicate",
    description:
      "Files are validated, checksummed with SHA-256, and queued via outbox messaging to replicate across healthy MinIO storage nodes.",
  },
  {
    step: "03",
    title: "Access & Govern",
    description:
      "Users manage their own files and versions seamlessly, while administrators oversee node quorum and search across all workspaces.",
  },
];

export function LandingPage() {
  const { status, user, getRedirectPath, signOut } = useAuth();
  const prefersReducedMotion = useReducedMotion();
  const isAuthenticated = status === "authenticated" && Boolean(user);

  return (
    <div className="relative isolate min-h-screen bg-[#04060c] text-slate-100 selection:bg-violet-500/30 selection:text-violet-100">
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-0 z-0 opacity-45"
      >
        <DistributedNetworkCanvas />
      </div>

      {/* Top Sticky Navigation */}
      <header className="sticky top-0 z-50 border-b border-white/[0.06] bg-[#04060c]/80 backdrop-blur-xl">
        <div className="mx-auto flex max-w-7xl items-center justify-between px-6 py-4 lg:px-10">
          <Link to="/" className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/15 bg-white/[0.04] shadow-[0_0_20px_rgba(139,92,246,0.25)]">
              <Layers className="h-4 w-4 text-violet-300" />
            </div>
            <div>
              <span className="text-sm font-semibold tracking-[0.2em] text-white">
                DFMS
              </span>
              <span className="hidden text-[11px] text-slate-400 sm:block">
                Distributed File Management
              </span>
            </div>
          </Link>

          <nav
            aria-label="Primary navigation"
            className="hidden items-center gap-8 text-xs font-medium tracking-wide text-slate-300 md:flex"
          >
            <a href="#features" className="transition-colors hover:text-white">
              Capabilities
            </a>
            <a href="#workflow" className="transition-colors hover:text-white">
              How It Works
            </a>
            <a href="#security" className="transition-colors hover:text-white">
              Architecture
            </a>
          </nav>

          <div className="flex items-center gap-3">
            {isAuthenticated && user ? (
              <>
                <Link
                  to={getRedirectPath(user.role)}
                  className="rounded-full bg-white px-4 py-2 text-xs font-semibold text-slate-950 transition-transform hover:scale-[1.02]"
                >
                  Open Workspace
                </Link>
                <button
                  type="button"
                  onClick={() => void signOut()}
                  className="rounded-full border border-white/15 px-4 py-2 text-xs font-medium text-slate-200 transition-colors hover:bg-white/[0.07]"
                >
                  Sign Out
                </button>
              </>
            ) : (
              <>
                <Link
                  to="/login?mode=signin"
                  className="rounded-full border border-white/15 px-4 py-2 text-xs font-medium text-slate-200 transition-colors hover:border-white/30 hover:bg-white/[0.06]"
                >
                  Sign In
                </Link>
                <Link
                  to="/login?mode=signup"
                  className="rounded-full bg-gradient-to-r from-violet-600 to-sky-500 px-4 py-2 text-xs font-semibold text-white shadow-[0_0_24px_-4px_rgba(139,92,246,0.65)] transition-transform hover:scale-[1.03]"
                >
                  Sign Up
                </Link>
              </>
            )}
          </div>
        </div>
      </header>

      {/* Hero Section */}
      <section
        id="hero"
        className="relative z-10 flex min-h-[82vh] items-center overflow-hidden border-b border-white/[0.06]"
      >
        <div
          aria-hidden="true"
          className="pointer-events-none absolute -top-40 left-1/4 h-[520px] w-[520px] rounded-full bg-violet-600/15 blur-[140px]"
        />
        <div
          aria-hidden="true"
          className="pointer-events-none absolute right-0 bottom-0 h-[440px] w-[440px] rounded-full bg-sky-500/10 blur-[130px]"
        />
        <div
          aria-hidden="true"
          className="dfms-noise pointer-events-none absolute inset-0 opacity-55"
        />

        <div className="relative z-10 mx-auto w-full max-w-7xl px-6 py-20 lg:px-10">
          <motion.div
            initial={{ opacity: 0, y: 18 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.7, ease: [0.22, 1, 0.36, 1] }}
            className="max-w-3xl"
          >
            <div className="mb-6 inline-flex items-center gap-2 rounded-full border border-violet-400/25 bg-violet-500/10 px-3.5 py-1.5 font-mono text-[11px] font-medium text-violet-200">
              <Sparkles className="h-3.5 w-3.5 text-violet-300" />
              <span>DISTRIBUTED STORAGE ORCHESTRATION</span>
            </div>

            <h1 className="text-4xl font-bold tracking-tight text-white sm:text-6xl lg:text-7xl lg:leading-[1.05]">
              YOUR DATA.
              <br />
              <span className="bg-gradient-to-r from-violet-300 via-white to-sky-300 bg-clip-text text-transparent">
                WITHOUT BOUNDARIES.
              </span>
            </h1>

            <p className="mt-6 max-w-xl text-base leading-relaxed text-slate-300 sm:text-lg">
              Store, replicate, and govern files across a fault-tolerant
              distributed storage cluster. Built for isolated user workspaces,
              cryptographic integrity, and centralized administrative control.
            </p>

            <div className="mt-9 flex flex-wrap items-center gap-4">
              {isAuthenticated && user ? (
                <Link
                  to={getRedirectPath(user.role)}
                  className="inline-flex items-center gap-2.5 rounded-full bg-white px-7 py-3.5 text-sm font-semibold text-slate-950 transition-transform hover:scale-[1.02]"
                >
                  <span>Enter Your Workspace</span>
                  <ArrowRight className="h-4 w-4" />
                </Link>
              ) : (
                <>
                  <Link
                    to="/login?mode=signup"
                    className="inline-flex items-center gap-2.5 rounded-full bg-gradient-to-r from-violet-600 via-indigo-600 to-sky-600 px-7 py-3.5 text-sm font-semibold text-white shadow-[0_10px_32px_-6px_rgba(124,58,237,0.6)] transition-transform hover:scale-[1.02]"
                  >
                    <span>Create Free Account</span>
                    <ArrowRight className="h-4 w-4" />
                  </Link>
                  <Link
                    to="/login?mode=signin"
                    className="inline-flex items-center gap-2 rounded-full border border-white/20 bg-white/[0.04] px-7 py-3.5 text-sm font-semibold text-white backdrop-blur-md transition-colors hover:bg-white/[0.1]"
                  >
                    <span>Sign In</span>
                  </Link>
                </>
              )}
            </div>

            {/* Telemetry / Spec Strip */}
            <div className="mt-14 grid grid-cols-2 gap-6 border-t border-white/[0.08] pt-8 sm:grid-cols-4">
              <div>
                <p className="font-mono text-xl font-semibold text-white">3x</p>
                <p className="mt-1 text-xs text-slate-400">
                  Automatic Node Replication
                </p>
              </div>
              <div>
                <p className="font-mono text-xl font-semibold text-violet-300">
                  SHA-256
                </p>
                <p className="mt-1 text-xs text-slate-400">
                  End-to-End Checksums
                </p>
              </div>
              <div>
                <p className="font-mono text-xl font-semibold text-sky-300">
                  RBAC
                </p>
                <p className="mt-1 text-xs text-slate-400">
                  Server-Enforced Roles
                </p>
              </div>
              <div>
                <p className="font-mono text-xl font-semibold text-emerald-300">
                  24/7
                </p>
                <p className="mt-1 text-xs text-slate-400">
                  Health & Quorum Monitoring
                </p>
              </div>
            </div>
          </motion.div>
        </div>
      </section>

      {/* Capabilities Grid */}
      <section
        id="features"
        className="relative z-10 mx-auto max-w-7xl px-6 py-24 lg:px-10"
      >
        <div className="max-w-2xl">
          <p className="font-mono text-xs uppercase tracking-[0.2em] text-violet-400">
            Platform Capabilities
          </p>
          <h2 className="mt-3 text-3xl font-semibold tracking-tight text-white sm:text-4xl">
            Engineered for resilient file infrastructure.
          </h2>
          <p className="mt-3 text-sm leading-relaxed text-slate-400 sm:text-base">
            Every layer of DFMS is built to keep user data isolated, verifiable,
            and highly available across distributed storage nodes.
          </p>
        </div>

        <div className="mt-12 grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
          {FEATURES.map((feature, idx) => {
            const Icon = feature.icon;
            return (
              <motion.div
                key={feature.title}
                initial={
                  prefersReducedMotion
                    ? false
                    : { opacity: 0, y: 34, rotateX: 7, scale: 0.96 }
                }
                whileInView={{ opacity: 1, y: 0, rotateX: 0, scale: 1 }}
                whileHover={
                  prefersReducedMotion
                    ? undefined
                    : { y: -8, scale: 1.015, rotateX: 1 }
                }
                viewport={{ once: false, amount: 0.25 }}
                transition={{
                  duration: 0.55,
                  delay: idx * 0.055,
                  ease: [0.22, 1, 0.36, 1],
                }}
                style={{ transformPerspective: 1000 }}
                className="dfms-feature-card group rounded-2xl p-6"
              >
                <div className="pointer-events-none absolute -right-14 -top-20 h-44 w-44 rounded-full bg-violet-500/10 opacity-70 blur-3xl transition-opacity duration-500 group-hover:opacity-100" />
                <div className="relative z-10">
                  <div className="flex items-center justify-between">
                    <div className="flex h-11 w-11 items-center justify-center rounded-2xl border border-violet-300/20 bg-gradient-to-br from-violet-400/15 to-sky-400/[0.06] text-violet-200 shadow-[inset_0_1px_0_rgba(255,255,255,0.12),0_8px_24px_-12px_rgba(139,92,246,0.8)] transition-transform duration-300 group-hover:rotate-[-5deg] group-hover:scale-105">
                      <Icon className="h-5 w-5" />
                    </div>
                    <span className="inline-flex items-center gap-2 rounded-full border border-white/[0.07] bg-slate-950/35 px-2.5 py-1 font-mono text-[9px] tracking-[0.18em] text-slate-400">
                      <span className="h-1 w-1 rounded-full bg-sky-300 shadow-[0_0_8px_rgba(125,211,252,0.9)]" />
                      {feature.tag}
                    </span>
                  </div>
                  <h3 className="mt-6 text-lg font-semibold tracking-tight text-white">
                    {feature.title}
                  </h3>
                  <p className="mt-2 text-sm leading-7 text-slate-400">
                    {feature.description}
                  </p>
                  <div className="mt-5 h-px w-full bg-gradient-to-r from-violet-300/45 via-sky-300/15 to-transparent opacity-60 transition-opacity duration-300 group-hover:opacity-100" />
                </div>
              </motion.div>
            );
          })}
        </div>
      </section>

      {/* Workflow Section */}
      <section
        id="workflow"
        className="relative z-10 border-y border-white/[0.06] bg-[#060913]/80 py-24"
      >
        <div className="mx-auto max-w-7xl px-6 lg:px-10">
          <div className="flex flex-col justify-between gap-4 md:flex-row md:items-end">
            <div>
              <p className="font-mono text-xs uppercase tracking-[0.2em] text-sky-400">
                Workflow
              </p>
              <h2 className="mt-3 text-3xl font-semibold tracking-tight text-white sm:text-4xl">
                From sign-up to distributed consensus.
              </h2>
            </div>
            <Link
              to="/login?mode=signup"
              className="inline-flex items-center gap-2 text-xs font-semibold text-violet-300 hover:text-violet-200"
            >
              <span>Provision your account</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </div>

          <div className="mt-12 grid gap-6 md:grid-cols-3">
            {WORKFLOW_STEPS.map((item) => (
              <div
                key={item.step}
                className="rounded-2xl border border-white/[0.08] bg-[#04060c]/80 p-7"
              >
                <span className="font-mono text-2xl font-bold text-violet-400/80">
                  {item.step}
                </span>
                <h3 className="mt-4 text-lg font-semibold text-white">
                  {item.title}
                </h3>
                <p className="mt-2.5 text-sm leading-relaxed text-slate-400">
                  {item.description}
                </p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Security & Architecture Callout */}
      <section
        id="security"
        className="relative z-10 mx-auto max-w-7xl px-6 py-24 lg:px-10"
      >
        <div className="dfms-glass relative overflow-hidden rounded-3xl p-8 sm:p-12">
          <div className="grid items-center gap-10 lg:grid-cols-2">
            <div>
              <div className="inline-flex items-center gap-2 rounded-full border border-emerald-400/20 bg-emerald-400/10 px-3 py-1 font-mono text-[11px] text-emerald-300">
                <ShieldCheck className="h-3.5 w-3.5" />
                <span>ZERO-TRUST IDENTITY & STORAGE</span>
              </div>
              <h2 className="mt-4 text-2xl font-semibold tracking-tight text-white sm:text-3xl">
                One gateway. Strict server-side role authority.
              </h2>
              <p className="mt-3 text-sm leading-relaxed text-slate-400 sm:text-base">
                Firebase Authentication verifies your identity, while the DFMS
                backend enforces database-backed roles, HttpOnly refresh
                sessions, and per-owner data isolation.
              </p>
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div className="rounded-2xl border border-white/[0.08] bg-[#070b15]/90 p-5">
                <Lock className="h-5 w-5 text-violet-400" />
                <h3 className="mt-3 text-sm font-semibold text-white">
                  User Data Isolation
                </h3>
                <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
                  Users only view, upload, and restore their own files unless
                  explicitly shared.
                </p>
              </div>
              <div className="rounded-2xl border border-white/[0.08] bg-[#070b15]/90 p-5">
                <Database className="h-5 w-5 text-sky-400" />
                <h3 className="mt-3 text-sm font-semibold text-white">
                  Admin Cluster Control
                </h3>
                <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
                  Administrators can search across all user files and monitor
                  storage node health.
                </p>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Closing CTA & Footer */}
      <footer className="relative z-10 border-t border-white/[0.06] bg-[#03050a]/80 py-16">
        <div className="mx-auto flex max-w-7xl flex-col items-start justify-between gap-8 px-6 sm:flex-row sm:items-center lg:px-10">
          <div>
            <h2 className="text-xl font-semibold text-white">
              Ready to access your distributed workspace?
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              DFMS — Distributed File Management System
            </p>
          </div>
          <div className="flex items-center gap-3">
            <Link
              to="/login?mode=signin"
              className="rounded-full border border-white/15 px-5 py-2.5 text-xs font-medium text-slate-200 transition-colors hover:bg-white/[0.06]"
            >
              Sign In
            </Link>
            <Link
              to="/login?mode=signup"
              className="rounded-full bg-white px-5 py-2.5 text-xs font-semibold text-slate-950 transition-transform hover:scale-[1.02]"
            >
              Create Account
            </Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
