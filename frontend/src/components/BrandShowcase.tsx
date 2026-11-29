import { motion } from "framer-motion";
import { DistributedNetworkCanvas } from "./DistributedNetworkCanvas";

export function BrandShowcase() {
  return (
    <section
      aria-label="DFMS Distributed Infrastructure"
      className="relative flex min-h-[280px] flex-col justify-between overflow-hidden border-b border-white/[0.06] bg-[#04060c] px-6 py-8 sm:min-h-[340px] sm:px-10 sm:py-10 lg:min-h-screen lg:w-[58%] lg:border-r lg:border-b-0 lg:px-14 lg:py-12"
    >
      {/* Atmospheric background gradients */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -top-32 -left-32 h-[480px] w-[480px] rounded-full bg-violet-600/15 blur-[130px]"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute right-0 bottom-0 h-[420px] w-[420px] rounded-full bg-sky-500/10 blur-[120px]"
      />
      <div
        aria-hidden="true"
        className="dfms-noise pointer-events-none absolute inset-0 opacity-60"
      />

      {/* Interactive 3D-parallax distributed storage network */}
      <DistributedNetworkCanvas />

      {/* Top brand mark */}
      <motion.div
        initial={{ opacity: 0, y: -8 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.6, ease: [0.22, 1, 0.36, 1] }}
        className="relative z-10 flex items-center gap-3.5"
      >
        <div className="relative flex h-10 w-10 items-center justify-center rounded-xl border border-white/15 bg-white/[0.04] shadow-[0_0_24px_rgba(139,92,246,0.28)] backdrop-blur-md">
          <svg
            viewBox="0 0 24 24"
            fill="none"
            className="h-5 w-5 text-violet-300"
            aria-hidden="true"
          >
            <circle cx="12" cy="12" r="2.5" fill="currentColor" />
            <circle cx="5" cy="6" r="1.5" stroke="#38bdf8" strokeWidth="1.5" />
            <circle cx="19" cy="6" r="1.5" stroke="currentColor" strokeWidth="1.5" />
            <circle cx="5" cy="18" r="1.5" stroke="currentColor" strokeWidth="1.5" />
            <circle cx="19" cy="18" r="1.5" stroke="#38bdf8" strokeWidth="1.5" />
            <path
              d="M6.4 7.2L10 10.2M17.6 7.2L14 10.2M6.4 16.8L10 13.8M17.6 16.8L14 13.8"
              stroke="currentColor"
              strokeOpacity="0.65"
              strokeWidth="1.25"
              strokeLinecap="round"
            />
          </svg>
        </div>
        <div>
          <div className="flex items-center gap-2">
            <span className="text-sm font-semibold tracking-[0.18em] text-white">
              DFMS
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-400/20 bg-emerald-400/10 px-2 py-0.5 font-mono text-[10px] font-medium text-emerald-300">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-400" />
              QUORUM ONLINE
            </span>
          </div>
          <p className="text-xs tracking-wide text-slate-400">
            Distributed File Management System
          </p>
        </div>
      </motion.div>

      {/* Bottom editorial headline & telemetry strip */}
      <div className="relative z-10 mt-10 max-w-xl lg:mt-0">
        <motion.h1
          initial={{ opacity: 0, y: 14 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.7, delay: 0.12, ease: [0.22, 1, 0.36, 1] }}
          className="text-3xl font-semibold tracking-tight text-white sm:text-4xl lg:text-5xl lg:leading-[1.12]"
        >
          Your data.
          <br />
          <span className="bg-gradient-to-r from-violet-300 via-slate-100 to-sky-300 bg-clip-text text-transparent">
            Without boundaries.
          </span>
        </motion.h1>

        <motion.p
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.7, delay: 0.24, ease: [0.22, 1, 0.36, 1] }}
          className="mt-4 max-w-md text-sm leading-relaxed text-slate-400 sm:text-base"
        >
          Securely orchestrating files across distributed storage
          infrastructure. Built for intelligent access, seamless management, and
          scalable storage.
        </motion.p>

        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ duration: 0.7, delay: 0.38 }}
          className="mt-6 hidden flex-wrap items-center gap-4 border-t border-white/[0.07] pt-5 font-mono text-[11px] text-slate-400 sm:flex"
        >
          <span className="flex items-center gap-2">
            <span className="h-1.5 w-1.5 rounded-full bg-violet-400" />
            3x Replication Consensus
          </span>
          <span className="text-slate-700">/</span>
          <span className="flex items-center gap-2">
            <span className="h-1.5 w-1.5 rounded-full bg-sky-400" />
            SHA-256 Integrity Verified
          </span>
          <span className="text-slate-700">/</span>
          <span>Zero-Trust Role Authority</span>
        </motion.div>
      </div>
    </section>
  );
}
