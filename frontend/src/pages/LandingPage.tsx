import { useState, useRef, useSyncExternalStore } from "react";
import {
  motion,
  useReducedMotion,
  useScroll,
  useTransform,
} from "framer-motion";
import {
  ArrowRight,
  Layers,
  ShieldCheck,
  History,
  FolderLock,
  Search,
  Activity,
  Server,
  ArrowDown, Pause, Play, FileText,
} from "lucide-react";
import { Link } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { ReplicaScene } from "../components/ReplicaScene";
import { DataOrbit } from "../components/DataOrbit";
import "./landing.css";

const features = [
  [
    Server,
    "Distributed storage",
    "Replicate file versions across healthy storage nodes. Track each copy independently.",
  ],
  [
    ShieldCheck,
    "SHA-256 verification",
    "Check file contents against a saved fingerprint to detect damage.",
  ],
  [
    History,
    "Version history",
    "Recover an earlier revision while preserving the file’s history.",
  ],
  [
    FolderLock,
    "Private workspaces",
    "Keep files private until you grant someone access.",
  ],
  [
    Search,
    "Global search",
    "Administrators can locate files across workspaces.",
  ],
  [
    Activity,
    "Audit and rate limits",
    "Review activity and limit repeated requests.",
  ],
] as const;
const steps = [
  [
    "Your private workspace",
    "Create an account. DFMS verifies your identity and keeps your files separate from other workspaces.",
  ],
  [
    "One upload, three copies",
    "In independent storage mode, DFMS can place copies on three nodes. Each copy is checked against the original.",
  ],
  [
    "Decide who gets access",
    "Choose a viewer or editor, set an expiry date and revoke access whenever you need to.",
  ],
];
const reveal = {
  initial: { opacity: 0, y: 36, filter: "blur(10px)" },
  whileInView: { opacity: 1, y: 0, filter: "blur(0px)" },
  viewport: { once: false, amount: 0.09 },
  transition: { duration: 0.85, ease: [0.22, 1, 0.36, 1] as const },
};
const mobile = window.matchMedia("(max-width:760px)");
function listen(callback: () => void) {
  mobile.addEventListener("change", callback);
  return () => mobile.removeEventListener("change", callback);
}
export function LandingPage() {
  const { status, user, getRedirectPath, signOut } = useAuth();
  const signed = status === "authenticated" && user;
  const reduced = useReducedMotion();
  const [paused, setPaused] = useState(false);
  const entrance = (delay = 0) => reduced || paused ? {
    initial: false as const,
    animate: reveal.whileInView,
    transition: { duration: 0 },
  } : { ...reveal, transition: { ...reveal.transition, delay } };
  const compact = useSyncExternalStore(listen, () => mobile.matches);
  const story = useRef<HTMLDivElement>(null);
  const { scrollYProgress, scrollY } = useScroll({
    target: story,
    offset: ["start 50%", "end end"],
  });
  const scene = useRef<HTMLElement>(null);
  const { scrollYProgress: inlineProgress } = useScroll({
    target: scene,
    offset: ["start 75%", "end 60%"],
  });
  const progress = useTransform(() =>
    reduced ? 1 : compact ? inlineProgress.get() : scrollYProgress.get(),
  );
  const caption = useTransform(progress, (p) =>
    p > 0.78
      ? "SHA-256 verified"
      : p > 0.42
        ? Math.min(3, Math.floor((p - 0.42) * 10) + 1) + " of 3 replicas"
        : p > 0.18
          ? "Private workspace"
          : "Atlas.pdf",
  );
  const top = useTransform(scrollY, [0, 150], [0, 10]);
  const action = (
    <Link
      className="cta"
      to={signed ? getRedirectPath(signed.role) : "/login?mode=signup"}
    >
      {signed ? "Open workspace" : "Create account"} <ArrowRight size={17} />
    </Link>
  );
  return (
    <div className="landing" data-paused={paused}>
      <motion.header style={{ y: reduced ? 0 : top }}>
        <Link to="/" className="wordmark">
          <Layers /> DFMS
        </Link>
        <nav>
          <a href="#workflow">How it works</a>
          <a href="#capabilities">Capabilities</a>
          <a href="#architecture">Architecture</a>
        </nav>
        <div>
          {signed ? (
            <button onClick={() => void signOut()}>Sign out</button>
          ) : (
            <Link to="/login?mode=signin">Sign in</Link>
          )}
          {action}
        </div>
      </motion.header>
      <main>
        <div className="opening">
          <section className="intro">
            <span className="kicker">Distributed file management</span>
            <h1>
              Your files.
              <br />
              <em>
                Everywhere.
              </em>
            </h1>
            <p>
              Store files across independent nodes, verify every copy and
              choose who can access your workspace.
            </p>
            <div className="actions">
              {action}
              <a href="#workflow">
                How it works <ArrowDown size={16} />
              </a>
            </div>
          </section>
          <div className="orbit-frame">
            <DataOrbit paused={paused} />
            <FileText className="core-file" strokeWidth={1.15} aria-hidden="true" />
          </div>
          <div className="transport">
            <a href="#workflow"><ArrowDown size={15} /> Scroll to explore</a>
            <span />
            {!reduced && (
              <button onClick={() => setPaused(!paused)} aria-label={paused ? "Play animation" : "Pause animation"}>
                {paused ? <Play size={14} /> : <Pause size={14} />}
              </button>
            )}
          </div>
        </div>
        <div className="story" ref={story}>
          <motion.figure ref={scene} {...entrance()}>
            <ReplicaScene progress={progress} />
            <motion.figcaption>{caption}</motion.figcaption>
          </motion.figure>
          <div id="workflow">
            {steps.map(([title, body], i) => (
              <motion.section key={title} {...entrance()}>
                <span className="kicker">How it works / 0{i + 1}</span>
                <h2>{title}</h2>
                <p>{body}</p>
                {i === 2 && (
                  <div className="roles">
                    Atlas.pdf <span>Viewer</span>
                    <span>Editor</span>
                  </div>
                )}
              </motion.section>
            ))}
          </div>
        </div>
        <section id="capabilities">
          <motion.span className="kicker" {...entrance()}>Capabilities</motion.span>
          <motion.h2 {...entrance(.07)}>From upload to recovery</motion.h2>
          <div className="tiles">
            {features.map(([Icon, title, body], i) => (
              <motion.article key={title} {...entrance(compact ? 0 : (i % 2) * .1)}>
                <Icon /><span className="feature-index">0{i + 1}</span>
                <h3>{title}</h3>
                <p>{body}</p>
              </motion.article>
            ))}
          </div>
        </section>
        <motion.section id="architecture" {...entrance()}>
          <span className="kicker">Architecture</span>
          <h2>Where your files live</h2>
          <p>
            Firebase verifies identity. The API checks permissions. PostgreSQL
            tracks ownership, versions and replica locations while MinIO stores
            file contents. Administrators monitor node health and quorum.
          </p>
          <div className="flow">
            {["Identity", "Access checks", "Metadata", "Storage"].map((t) => (
              <span key={t}>{t}</span>
            ))}
          </div>
        </motion.section>
        <motion.section className="close" {...entrance()}>
          <h2>Ready for your workspace?</h2>
          {action}
        </motion.section>
      </main>
      <motion.footer {...entrance()}>DFMS · Distributed File Management System</motion.footer>
    </div>
  );
}
