import { useEffect, useRef } from "react";
import { useReducedMotion } from "framer-motion";

interface NetworkNode {
  id: string;
  label: string;
  role: "coordinator" | "storage" | "edge";
  /** Normalized base coordinates (-1..1 around center) */
  bx: number;
  by: number;
  bz: number;
  radius: number;
  phase: number;
  color: string;
}

interface DataPacket {
  fromIdx: number;
  toIdx: number;
  progress: number;
  speed: number;
  color: string;
}

interface FloatingShard {
  x: number;
  y: number;
  z: number;
  vx: number;
  vy: number;
  tag: string;
  alpha: number;
}

interface AmbientParticle {
  x: number;
  y: number;
  size: number;
  alpha: number;
  speedY: number;
}

interface ShatterPoint {
  x: number;
  y: number;
}

interface GlassShard {
  points: [ShatterPoint, ShatterPoint, ShatterPoint];
  centerX: number;
  centerY: number;
  spreadX: number;
  spreadY: number;
  rotation: number;
}

const NODES: NetworkNode[] = [
  {
    id: "coord",
    label: "COORD-CORE",
    role: "coordinator",
    bx: 0,
    by: 0,
    bz: 0.25,
    radius: 14,
    phase: 0,
    color: "#a78bfa",
  },
  {
    id: "n1",
    label: "NODE-01",
    role: "storage",
    bx: -0.52,
    by: -0.34,
    bz: 0.1,
    radius: 8,
    phase: 1.1,
    color: "#38bdf8",
  },
  {
    id: "n2",
    label: "NODE-02",
    role: "storage",
    bx: 0.54,
    by: -0.28,
    bz: 0.35,
    radius: 9,
    phase: 2.3,
    color: "#8b5cf6",
  },
  {
    id: "n3",
    label: "NODE-03",
    role: "storage",
    bx: -0.46,
    by: 0.42,
    bz: 0.3,
    radius: 8.5,
    phase: 3.4,
    color: "#38bdf8",
  },
  {
    id: "n4",
    label: "NODE-04",
    role: "storage",
    bx: 0.48,
    by: 0.38,
    bz: 0.05,
    radius: 8,
    phase: 4.7,
    color: "#818cf8",
  },
  {
    id: "e1",
    label: "REPLICA-A",
    role: "edge",
    bx: -0.14,
    by: -0.62,
    bz: -0.15,
    radius: 5.5,
    phase: 0.7,
    color: "#60a5fa",
  },
  {
    id: "e2",
    label: "REPLICA-B",
    role: "edge",
    bx: 0.18,
    by: 0.64,
    bz: -0.1,
    radius: 5.5,
    phase: 5.1,
    color: "#c084fc",
  },
  {
    id: "e3",
    label: "QUORUM-C",
    role: "edge",
    bx: -0.76,
    by: 0.04,
    bz: -0.2,
    radius: 5,
    phase: 2.9,
    color: "#38bdf8",
  },
  {
    id: "e4",
    label: "QUORUM-D",
    role: "edge",
    bx: 0.76,
    by: 0.06,
    bz: -0.18,
    radius: 5,
    phase: 4.0,
    color: "#a78bfa",
  },
];

const EDGES: [number, number][] = [
  [0, 1],
  [0, 2],
  [0, 3],
  [0, 4],
  [0, 5],
  [0, 6],
  [1, 2],
  [1, 3],
  [1, 5],
  [1, 7],
  [2, 4],
  [2, 5],
  [2, 8],
  [3, 4],
  [3, 6],
  [3, 7],
  [4, 6],
  [4, 8],
];

const SHARD_TAGS = ["SHA-256", "3x REP", "RAFT", "SYNC", "BLOB", "META"];
const SHATTER_RIM: ShatterPoint[] = [
  { x: 0, y: 0 },
  { x: 0.22, y: 0.02 },
  { x: 0.46, y: 0 },
  { x: 0.72, y: 0.03 },
  { x: 1, y: 0 },
  { x: 0.98, y: 0.28 },
  { x: 1, y: 0.56 },
  { x: 0.97, y: 0.78 },
  { x: 1, y: 1 },
  { x: 0.72, y: 0.97 },
  { x: 0.48, y: 1 },
  { x: 0.24, y: 0.98 },
  { x: 0, y: 1 },
  { x: 0.03, y: 0.74 },
  { x: 0, y: 0.48 },
  { x: 0.02, y: 0.22 },
];
const GLASS_SHARDS: GlassShard[] = SHATTER_RIM.map((point, index) => {
  const next = SHATTER_RIM[(index + 1) % SHATTER_RIM.length];
  const centerX = (0.5 + point.x + next.x) / 3;
  const centerY = (0.5 + point.y + next.y) / 3;

  return {
    points: [{ x: 0.5, y: 0.5 }, point, next],
    centerX,
    centerY,
    spreadX: (centerX - 0.5) * 0.78 + ((index % 3) - 1) * 0.05,
    spreadY: (centerY - 0.5) * 0.78 + ((index % 4) - 1.5) * 0.035,
    rotation:
      (index % 2 === 0 ? -1 : 1) *
      (9 + (index % 4) * 3) *
      (Math.PI / 180),
  };
});

export function DistributedNetworkCanvas() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const prefersReducedMotion = useReducedMotion();

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const displayCtx = canvas.getContext("2d");
    const sceneCanvas = document.createElement("canvas");
    const ctx = sceneCanvas.getContext("2d");
    if (!displayCtx || !ctx) return;

    let animationFrameId = 0;
    let width = 0;
    let height = 0;
    let dpr = Math.min(window.devicePixelRatio || 1, 2);
    let targetScrollProgress = 0;
    let currentScrollProgress = 0;

    const pointer = {
      targetX: 0.5,
      targetY: 0.5,
      x: 0.5,
      y: 0.5,
      active: false,
    };

    const packets: DataPacket[] = EDGES.slice(0, 12).map(([fromIdx, toIdx], idx) => ({
      fromIdx: idx % 2 === 0 ? fromIdx : toIdx,
      toIdx: idx % 2 === 0 ? toIdx : fromIdx,
      progress: (idx * 0.17) % 1,
      speed: 0.0022 + (idx % 4) * 0.00055,
      color: idx % 2 === 0 ? "#38bdf8" : "#a78bfa",
    }));

    const shards: FloatingShard[] = SHARD_TAGS.map((tag, i) => ({
      x: 0.18 + ((i * 0.14) % 0.68),
      y: 0.2 + ((i * 0.19) % 0.6),
      z: (i % 3) * 0.2,
      vx: (i % 2 === 0 ? 1 : -1) * 0.00014,
      vy: -0.00012 - (i % 3) * 0.00004,
      tag,
      alpha: 0.25 + (i % 3) * 0.1,
    }));

    const particles: AmbientParticle[] = Array.from({ length: 42 }, (_, i) => ({
      x: ((i * 73) % 100) / 100,
      y: ((i * 41) % 100) / 100,
      size: 0.7 + (i % 3) * 0.55,
      alpha: 0.12 + (i % 4) * 0.07,
      speedY: 0.00012 + (i % 5) * 0.00004,
    }));

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      width = rect.width;
      height = rect.height;
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.max(1, Math.floor(width * dpr));
      canvas.height = Math.max(1, Math.floor(height * dpr));
      sceneCanvas.width = canvas.width;
      sceneCanvas.height = canvas.height;
      displayCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    const updateScrollProgress = () => {
      const hero = document.getElementById("hero");
      if (!hero) {
        targetScrollProgress = 0;
        return;
      }
      targetScrollProgress = Math.max(
        0,
        Math.min(1, -hero.getBoundingClientRect().top / hero.offsetHeight),
      );
    };

    const handlePointerMove = (e: PointerEvent) => {
      const rect = canvas.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return;
      pointer.targetX = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
      pointer.targetY = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
      pointer.active = true;
    };

    const handlePointerLeave = () => {
      pointer.active = false;
      pointer.targetX = 0.5;
      pointer.targetY = 0.5;
    };

    resize();
    updateScrollProgress();
    window.addEventListener("resize", resize);
    window.addEventListener("scroll", updateScrollProgress, { passive: true });
    window.addEventListener("pointermove", handlePointerMove, { passive: true });
    window.addEventListener("blur", handlePointerLeave);

    let startTime = performance.now();

    const render = (now: number) => {
      const elapsed = prefersReducedMotion ? 0 : (now - startTime) * 0.001;
      currentScrollProgress +=
        (targetScrollProgress - currentScrollProgress) * 0.12;

      // Smooth cursor interpolation
      pointer.x += (pointer.targetX - pointer.x) * 0.06;
      pointer.y += (pointer.targetY - pointer.y) * 0.06;

      ctx.clearRect(0, 0, width, height);

      const centerX = width * 0.52;
      const centerY = height * 0.5;
      const scale = Math.min(width, height) * 0.42;

      const parallaxX = (pointer.x - 0.5) * 28;
      const parallaxY = (pointer.y - 0.5) * 22;

      // Cursor-following ambient glow
      const glowX = pointer.x * width;
      const glowY = pointer.y * height;
      const cursorGlow = ctx.createRadialGradient(
        glowX,
        glowY,
        0,
        glowX,
        glowY,
        Math.max(width, height) * 0.42,
      );
      cursorGlow.addColorStop(0, "rgba(139, 92, 246, 0.14)");
      cursorGlow.addColorStop(0.45, "rgba(56, 189, 248, 0.06)");
      cursorGlow.addColorStop(1, "rgba(4, 6, 12, 0)");
      ctx.fillStyle = cursorGlow;
      ctx.fillRect(0, 0, width, height);

      // Ambient particles
      for (const p of particles) {
        if (!prefersReducedMotion) {
          p.y -= p.speedY;
          if (p.y < 0) p.y = 1;
        }
        const px = p.x * width + parallaxX * 0.25;
        const py = p.y * height + parallaxY * 0.25;
        ctx.fillStyle = `rgba(148, 163, 184, ${p.alpha})`;
        ctx.beginPath();
        ctx.arc(px, py, p.size, 0, Math.PI * 2);
        ctx.fill();
      }

      // Compute projected 2D coordinates for each node
      const projected = NODES.map((node) => {
        const driftX = prefersReducedMotion
          ? 0
          : Math.sin(elapsed * 0.7 + node.phase) * 0.018;
        const driftY = prefersReducedMotion
          ? 0
          : Math.cos(elapsed * 0.55 + node.phase) * 0.018;
        const depthFactor = 1 + node.bz * 0.28;
        const sx =
          centerX +
          (node.bx + driftX) * scale * depthFactor +
          parallaxX * (0.55 + node.bz);
        const sy =
          centerY +
          (node.by + driftY) * scale * depthFactor +
          parallaxY * (0.55 + node.bz);

        const dx = sx - glowX;
        const dy = sy - glowY;
        const dist = Math.hypot(dx, dy);
        const proximity = pointer.active ? Math.max(0, 1 - dist / 190) : 0;

        return { node, sx, sy, proximity };
      });

      // Floating file shard representations
      ctx.font = '500 9px "JetBrains Mono", monospace';
      for (const shard of shards) {
        if (!prefersReducedMotion) {
          shard.x += shard.vx;
          shard.y += shard.vy;
          if (shard.y < 0.08) shard.y = 0.92;
          if (shard.x < 0.08 || shard.x > 0.92) shard.vx *= -1;
        }
        const fx = shard.x * width + parallaxX * (0.35 + shard.z);
        const fy = shard.y * height + parallaxY * (0.35 + shard.z);
        ctx.save();
        ctx.translate(fx, fy);
        ctx.strokeStyle = `rgba(148, 163, 184, ${shard.alpha * 0.5})`;
        ctx.fillStyle = `rgba(15, 23, 42, ${shard.alpha * 0.75})`;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.roundRect(-24, -10, 48, 20, 4);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = `rgba(186, 230, 253, ${shard.alpha + 0.15})`;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(shard.tag, 0, 0.5);
        ctx.restore();
      }

      // Draw network connections
      for (const [aIdx, bIdx] of EDGES) {
        const a = projected[aIdx];
        const b = projected[bIdx];
        const edgeGlow = Math.max(a.proximity, b.proximity);
        const baseAlpha = a.node.role === "coordinator" || b.node.role === "coordinator" ? 0.28 : 0.14;
        const alpha = Math.min(0.85, baseAlpha + edgeGlow * 0.5);

        const grad = ctx.createLinearGradient(a.sx, a.sy, b.sx, b.sy);
        grad.addColorStop(0, `rgba(139, 92, 246, ${alpha})`);
        grad.addColorStop(1, `rgba(56, 189, 248, ${alpha})`);

        ctx.strokeStyle = grad;
        ctx.lineWidth = 1 + edgeGlow * 1.4;
        ctx.beginPath();
        ctx.moveTo(a.sx, a.sy);
        ctx.lineTo(b.sx, b.sy);
        ctx.stroke();
      }

      // Draw animated data packets along edges
      for (const pkt of packets) {
        if (!prefersReducedMotion) {
          pkt.progress += pkt.speed;
          if (pkt.progress >= 1) {
            pkt.progress = 0;
            // Reverse direction occasionally for organic bidirectional sync
            const prevFrom = pkt.fromIdx;
            pkt.fromIdx = pkt.toIdx;
            pkt.toIdx = prevFrom;
          }
        }
        const from = projected[pkt.fromIdx];
        const to = projected[pkt.toIdx];
        const px = from.sx + (to.sx - from.sx) * pkt.progress;
        const py = from.sy + (to.sy - from.sy) * pkt.progress;

        // Packet trail
        const trailT = Math.max(0, pkt.progress - 0.09);
        const tx = from.sx + (to.sx - from.sx) * trailT;
        const ty = from.sy + (to.sy - from.sy) * trailT;

        const trailGrad = ctx.createLinearGradient(tx, ty, px, py);
        trailGrad.addColorStop(0, "rgba(56, 189, 248, 0)");
        trailGrad.addColorStop(1, pkt.color);
        ctx.strokeStyle = trailGrad;
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(tx, ty);
        ctx.lineTo(px, py);
        ctx.stroke();

        // Packet core
        ctx.fillStyle = "#f8fafc";
        ctx.shadowColor = pkt.color;
        ctx.shadowBlur = 10;
        ctx.beginPath();
        ctx.arc(px, py, 2.2, 0, Math.PI * 2);
        ctx.fill();
        ctx.shadowBlur = 0;
      }

      // Draw nodes with orbital halos & proximity highlight
      for (const item of projected) {
        const { node, sx, sy, proximity } = item;
        const pulse = prefersReducedMotion
          ? 0
          : Math.sin(elapsed * 2 + node.phase) * 0.5 + 0.5;
        const r = node.radius * (1 + proximity * 0.25);

        // Outer halo
        const haloRadius = r * (2.5 + pulse * 0.7 + proximity * 1.4);
        const halo = ctx.createRadialGradient(sx, sy, 0, sx, sy, haloRadius);
        halo.addColorStop(
          0,
          node.role === "coordinator"
            ? `rgba(139, 92, 246, ${0.38 + proximity * 0.35})`
            : `rgba(56, 189, 248, ${0.22 + proximity * 0.35})`,
        );
        halo.addColorStop(1, "rgba(4, 6, 12, 0)");
        ctx.fillStyle = halo;
        ctx.beginPath();
        ctx.arc(sx, sy, haloRadius, 0, Math.PI * 2);
        ctx.fill();

        // Coordinator orbital ring
        if (node.role === "coordinator") {
          ctx.save();
          ctx.translate(sx, sy);
          ctx.rotate(elapsed * 0.35);
          ctx.strokeStyle = "rgba(167, 139, 250, 0.45)";
          ctx.lineWidth = 1;
          ctx.setLineDash([4, 6]);
          ctx.beginPath();
          ctx.arc(0, 0, r * 2.15, 0, Math.PI * 2);
          ctx.stroke();
          ctx.restore();
        }

        // Node body
        ctx.fillStyle = "#090d18";
        ctx.strokeStyle = node.color;
        ctx.lineWidth = 1.5 + proximity * 1;
        ctx.beginPath();
        ctx.arc(sx, sy, r, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();

        // Inner core dot
        ctx.fillStyle = node.color;
        ctx.beginPath();
        ctx.arc(sx, sy, r * 0.4, 0, Math.PI * 2);
        ctx.fill();

        // Node label
        if (node.role !== "edge" || proximity > 0.25) {
          ctx.font = '500 9.5px "JetBrains Mono", monospace';
          ctx.fillStyle = `rgba(226, 232, 240, ${0.42 + proximity * 0.55})`;
          ctx.textAlign = "center";
          ctx.fillText(node.label, sx, sy + r + 14);
        }
      }

      const scrollProgress = prefersReducedMotion ? 0 : currentScrollProgress;
      const fractureProgress = Math.max(
        0,
        Math.min(1, (scrollProgress - 0.2) / 0.76),
      );
      displayCtx.clearRect(0, 0, width, height);

      if (fractureProgress === 0) {
        displayCtx.drawImage(sceneCanvas, 0, 0, width, height);
      } else {
        for (const shard of GLASS_SHARDS) {
          const centerX = shard.centerX * width;
          const centerY = shard.centerY * height;
          const offsetX = shard.spreadX * width * fractureProgress;
          const offsetY = shard.spreadY * height * fractureProgress;
          const shardPoints = shard.points.map((point) => ({
            x: point.x * width,
            y: point.y * height,
          }));

          displayCtx.save();
          displayCtx.globalAlpha = 1 - fractureProgress;
          displayCtx.translate(centerX + offsetX, centerY + offsetY);
          displayCtx.rotate(shard.rotation * fractureProgress);
          displayCtx.translate(-centerX, -centerY);
          displayCtx.beginPath();
          displayCtx.moveTo(shardPoints[0].x, shardPoints[0].y);
          for (const point of shardPoints.slice(1)) {
            displayCtx.lineTo(point.x, point.y);
          }
          displayCtx.closePath();
          displayCtx.clip();
          displayCtx.drawImage(sceneCanvas, 0, 0, width, height);

          displayCtx.beginPath();
          displayCtx.moveTo(shardPoints[0].x, shardPoints[0].y);
          for (const point of shardPoints.slice(1)) {
            displayCtx.lineTo(point.x, point.y);
          }
          displayCtx.closePath();
          displayCtx.strokeStyle = `rgba(219, 234, 254, ${fractureProgress * 0.55})`;
          displayCtx.lineWidth = 1;
          displayCtx.stroke();
          displayCtx.restore();
        }
      }

      const crackProgress = Math.min(1, scrollProgress / 0.2);
      if (crackProgress > 0 && fractureProgress < 0.25) {
        displayCtx.save();
        displayCtx.globalAlpha = crackProgress * (1 - fractureProgress * 4);
        displayCtx.strokeStyle = "rgba(224, 242, 254, 0.9)";
        displayCtx.shadowColor = "rgba(125, 211, 252, 0.9)";
        displayCtx.shadowBlur = 12;
        displayCtx.lineWidth = 1.15;

        const impactX = width * 0.52;
        const impactY = height * 0.5;
        for (let index = 0; index < SHATTER_RIM.length; index += 2) {
          const point = SHATTER_RIM[index];
          const endX = point.x * width;
          const endY = point.y * height;
          const bendX =
            impactX + (endX - impactX) * 0.52 + Math.sin(index * 2.4) * 10;
          const bendY =
            impactY + (endY - impactY) * 0.52 + Math.cos(index * 1.7) * 10;

          displayCtx.beginPath();
          displayCtx.moveTo(impactX, impactY);
          displayCtx.lineTo(bendX, bendY);
          displayCtx.lineTo(endX, endY);
          displayCtx.stroke();
        }
        displayCtx.restore();
      }

      if (!prefersReducedMotion) {
        animationFrameId = requestAnimationFrame(render);
      }
    };

    if (prefersReducedMotion) {
      render(performance.now());
    } else {
      animationFrameId = requestAnimationFrame(render);
    }

    return () => {
      cancelAnimationFrame(animationFrameId);
      window.removeEventListener("resize", resize);
      window.removeEventListener("scroll", updateScrollProgress);
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("blur", handlePointerLeave);
    };
  }, [prefersReducedMotion]);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      className="pointer-events-none absolute inset-0 h-full w-full"
    />
  );
}
