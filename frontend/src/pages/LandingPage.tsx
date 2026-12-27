import { useRef, useSyncExternalStore } from "react";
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
  ArrowDown,
} from "lucide-react";
import { Link } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { ReplicaScene } from "../components/ReplicaScene";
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
  initial: { opacity: 0, y: 24 },
  whileInView: { opacity: 1, y: 0 },
  viewport: { once: true, amount: 0.15 },
  transition: { duration: 0.62, ease: [0.22, 1, 0.36, 1] as const },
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
  const compact = useSyncExternalStore(listen, () => mobile.matches);
  const story = useRef<HTMLDivElement>(null);
  const { scrollYProgress, scrollY } = useScroll({
    target: story,
    offset: ["start start", "end end"],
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
    p > 0.79
      ? "SHA-256 verified"
      : p > 0.44
        ? Math.min(3, Math.floor((p - 0.44) * 10) + 1) + " of 3 replicas"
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
    <div className="landing">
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
        <div className="story" ref={story}>
          <section className="intro">
            <span className="kicker">Distributed file management</span>
            <h1>
              Your data.
              <br />
              <em>
                Without
                <br />
                boundaries.
              </em>
            </h1>
            <p>
              Keep your files in a private workspace, verify every copy and
              control who can access them.
            </p>
            <div className="actions">
              {action}
              <a href="#workflow">
                How it works <ArrowDown size={16} />
              </a>
            </div>
          </section>
          <figure ref={scene}>
            <ReplicaScene progress={progress} />
            <motion.figcaption>{caption}</motion.figcaption>
          </figure>
          <div id="workflow">
            {steps.map(([title, body], i) => (
              <motion.section key={title} {...(reduced ? {} : reveal)}>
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
          <span className="kicker">Capabilities</span>
          <h2>From upload to recovery</h2>
          <div className="tiles">
            {features.map(([Icon, title, body]) => (
              <motion.article key={title} {...(reduced ? {} : reveal)}>
                <Icon />
                <h3>{title}</h3>
                <p>{body}</p>
              </motion.article>
            ))}
          </div>
        </section>
        <motion.section id="architecture" {...(reduced ? {} : reveal)}>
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
        <section className="close">
          <h2>Ready for your workspace?</h2>
          {action}
        </section>
      </main>
      <footer>DFMS · Distributed File Management System</footer>
    </div>
  );
}
