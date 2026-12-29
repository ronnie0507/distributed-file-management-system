import { useEffect, useRef } from "react";
import { useReducedMotion } from "framer-motion";

// Project a twisted ribbon around the file. The bright points travel along
// the same curves as the filaments, even as the viewing angle shifts.
export function DataOrbit({ paused = false }: { paused?: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const reduced = useReducedMotion();
  const elapsed = useRef(0);

  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    let frame = 0, last = 0, dx = 0, dy = 0, tx = 0, ty = 0;
    const still = reduced || paused;
    const tau = Math.PI * 2;
    const { sin, cos } = Math;
    function point(a: number, strand: number, t: number) {
      const twist = 3 * a + t;
      const radius = 206 + 29 * sin(2*a - t) + strand * (38 + 30*cos(twist));
      const z = 78*sin(twist)*strand + 40*cos(2*a + t);
      const perspective = 850 / (850 - z);
      return [
        (radius*cos(a) + z*dx) * perspective,
        (radius*sin(a)*.88 + z*(.62 + dy)) * perspective,
      ];
    }
    const paint = (now: number) => {
      if (!still) frame = requestAnimationFrame(paint);
      if (last && now-last < 32) return;
      if (last) elapsed.current += Math.min(50, now-last);
      last = now;
      const t = elapsed.current * .00032;
      dx += (tx-dx)*.08;
      dy += (ty-dy)*.08;
      ctx.clearRect(0,0,canvas.width,canvas.height);
      ctx.save();
      const scale = canvas.width / 720;
      ctx.scale(scale,scale);
      ctx.translate(360,360);
      ctx.rotate(-.6 + dx*.3);
      ctx.globalCompositeOperation = "lighter";
      const ink = ctx.createLinearGradient(-200,-180,180,200);
      ink.addColorStop(0,"#68f2cb");
      ink.addColorStop(.32,"#369481");
      ink.addColorStop(.56,"#bafa30");
      ink.addColorStop(.83,"#e3ff67");
      ink.addColorStop(1,"#478960");
      ctx.strokeStyle = ctx.fillStyle = ink;
      for (let i=0;i<56;i++) {
        const strand = (i-28)/28;
        ctx.beginPath();
        for(let j=0;j<=150;j++) {
          const [x,y] = point(tau*j/150,strand,t);
          ctx.lineTo(x,y);
        }
        ctx.closePath();
        ctx.lineWidth = i%7 ? .7 : 1.35;
        ctx.globalAlpha = i%7 ? .16 : .52;
        ctx.stroke();
        for(let k=0;k<32;k++) {
          const phase = i*37.39 + k*3.886 + t*(.52 + i*.003);
          const [x,y] = point(phase,strand + .42*sin(i*k*47),t);
          const size = .9 + .68*sin(phase*5+i) + (k===0 ? 1.7 : 0);
          ctx.globalAlpha = .36 + .32*cos(phase*3 + k);
          ctx.fillRect(x,y,size,size);
        }
      }
      ctx.restore();
    };
    const pointer = (event: PointerEvent) => {
      if (event.pointerType === "touch") return;
      tx = (event.clientX / innerWidth - .5)*.85;
      ty = (event.clientY / innerHeight - .5)*.65;
    };
    const visibility = new IntersectionObserver(([entry]) => {
      cancelAnimationFrame(frame);
      last = 0;
      if (entry.isIntersecting) paint(performance.now());
    });
    visibility.observe(canvas);
    if (!still) window.addEventListener("pointermove",pointer);
    return () => {
      visibility.disconnect();
      window.removeEventListener("pointermove",pointer);
      cancelAnimationFrame(frame);
    };
  }, [paused, reduced]);

  return <canvas ref={ref} className="data-orbit" width="900" height="900" aria-hidden="true" />;
}
