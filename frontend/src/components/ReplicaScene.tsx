import { motion, useTransform, type MotionValue } from "framer-motion";

const nodes = [
  [110, 308],
  [490, 308],
  [300, 420],
];

function Node({
  index,
  progress,
}: {
  index: number;
  progress: MotionValue<number>;
}) {
  const [x, y] = nodes[index];
  const start = 0.31 + index * 0.1;
  const fill = useTransform(progress, [start, start + 0.14], [0, 1]);
  const light = useTransform(fill, [0, 0.85, 1], [0.28, 0.45, 1]);
  const copyX = useTransform(fill, [0, 0.14, 1], [300, 300, x]);
  const copyY = useTransform(fill, [0, 0.14, 1], [245, 272, y]);
  const visibility = useTransform(fill, [0, 0.12, 0.85, 1], [0, 1, 1, 0]);
  const path = "M300 245 V272 L" + x + " " + y;
  return (
    <>
      <path d={path} stroke="#889d69" strokeDasharray="4 6" fill="none" />
      <motion.path
        d={path}
        fill="none"
        stroke="#d3ff56"
        strokeWidth="3"
        style={{ pathLength: fill }}
      />
      <motion.g style={{ x: copyX, y: copyY, opacity: visibility }}>
        <path d="M-10 -14H3L10 -7V14H-10Z" fill="#ddffa4" stroke="white" />
        <path
          d="M3 -14V-7H10M-6 -2H5M-6 4H2"
          fill="none"
          stroke="#395027"
          strokeWidth="2"
        />
      </motion.g>
      <g transform={"translate(" + x + " " + y + ")"}>
        {[44, 22, 0].map((d) => (
          <g key={d} transform={"translate(0 " + d + ")"}>
            <path
              d="M-77 0v13q0 5 8 9l62 27q7 3 14 0l62-27q8-4 8-9V0"
              fill="url(#edge)"
              stroke="#748655"
            />
            <path
              d="M-70 -6L-9 -33Q0 -37 9 -33L70 -6Q84 0 70 6L9 33Q0 37 -9 33L-70 6Q-84 0 -70 -6"
              fill="url(#pane)"
              stroke="#d7ffc5"
            />
            <motion.circle
              cx="54"
              cy="21"
              r="3"
              fill="#d2ff55"
              style={{ opacity: light }}
            />
          </g>
        ))}
        <motion.g style={{ opacity: light }}>
          <ellipse rx="32" ry="14" fill="#caff55" filter="url(#halo)" />
          <path d="M-22 0L0 -10L22 0L0 10Z" fill="#f0ffcc" />
        </motion.g>
      </g>
    </>
  );
}

export function ReplicaScene({ progress }: { progress: MotionValue<number> }) {
  const y = useTransform(progress, [0, 0.25, 0.72, 1], [-18, 14, 14, -6]);
  const lock = useTransform(progress, [0.08, 0.25], [0, 1]);
  const check = useTransform(progress, [0.65, 0.8], [0, 1]);
  const sweep = useTransform(progress, [0.66, 0.84], [0, 132]);
  return (
    <svg
      viewBox="0 0 600 560"
      role="img"
      aria-label="Illustration of one document replicated to three storage nodes"
    >
      <defs>
        <linearGradient id="edge">
          <stop stopColor="#485733" />
          <stop offset=".5" stopColor="#0b1713" />
          <stop offset="1" stopColor="#406654" />
        </linearGradient>
        <linearGradient id="pane" x2="1" y2="1">
          <stop stopColor="#ebffbf" />
          <stop offset=".32" stopColor="#729452" />
          <stop offset=".68" stopColor="#18362d" />
          <stop offset="1" stopColor="#91efcd" />
        </linearGradient>
        <linearGradient id="sheet" x2=".9" y2="1">
          <stop stopColor="#f5ffcf" />
          <stop offset=".43" stopColor="#95bf58" />
          <stop offset="1" stopColor="#246c5a" stopOpacity=".68" />
        </linearGradient>
        <filter id="halo" x="-100%" y="-100%" width="300%" height="300%">
          <feGaussianBlur stdDeviation="12" />
        </filter>
      </defs>
      {[1, 0.83, 0.66].map((s) => (
        <ellipse
          key={s}
          cx="300"
          cy="335"
          rx={285 * s}
          ry={151 * s}
          stroke="#cafea4"
          strokeOpacity=".17"
          fill="none"
          strokeDasharray={s === 1 ? "3 7" : undefined}
        />
      ))}
      <motion.ellipse
        cx="300"
        cy="334"
        rx="285"
        ry="151"
        fill="#a9fd8009"
        stroke="#c9ff60"
        strokeOpacity=".52"
        style={{ pathLength: lock }}
      />
      {nodes.map((_, i) => (
        <Node key={i} index={i} progress={progress} />
      ))}
      <g transform="translate(300 227)">
        <path
          d="M-105 0L0 -48L105 0L0 48Z"
          fill="url(#pane)"
          stroke="#dbffbc"
        />
        <ellipse rx="72" ry="13" filter="url(#halo)" fill="#c6ff4e" />
      </g>
      <motion.g style={{ y }}>
        <g transform="translate(229 43) skewY(-8)">
          {[-20, -10, 0].map((dx) => (
            <path
              key={dx}
              transform={"translate(" + dx + " " + -dx * 0.6 + ")"}
              d="M0 16Q0 0 16 0H101L142 43V163Q142 179 126 179H16Q0 179 0 163Z"
              stroke="#f2ffdb"
              strokeWidth="2"
              opacity={dx ? 0.35 : 1}
              fill="url(#sheet)"
            />
          ))}
          <path d="M100 0V31Q100 44 114 44H142" fill="#e8ffbf" />
          <path
            d="M26 59h38M26 85h87M26 105h72M26 125h47"
            stroke="white"
            strokeWidth="6"
            strokeLinecap="round"
            opacity=".79"
          />
          <motion.path
            d="M4 21H138"
            stroke="#ccff55"
            strokeWidth="3"
            style={{
              y: sweep,
              opacity: useTransform(
                progress,
                [0.65, 0.69, 0.8, 0.85],
                [0, 1, 1, 0],
              ),
            }}
          />
        </g>
      </motion.g>
      <motion.g style={{ opacity: lock }} transform="translate(372 165)">
        <circle r="36" fill="#152914" stroke="#ddff9c" />
        <path
          d="M-9 -3v-6a9 9 0 0 1 18 0v6M-14 -3H14V16H-14Z"
          stroke="#edffae"
          strokeWidth="3"
          fill="none"
        />
        <motion.g style={{ opacity: check }}>
          <circle r="35" fill="#86f1dc" />
          <path
            d="M-14 0l10 10 19-21"
            stroke="#0c2615"
            strokeWidth="5"
            fill="none"
          />
        </motion.g>
      </motion.g>
    </svg>
  );
}
