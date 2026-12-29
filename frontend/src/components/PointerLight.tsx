import { useEffect, useRef } from "react";
import { useReducedMotion } from "framer-motion";
import { useLocation } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import "./interaction.css";

// Only decorative layers move. The reference frames stay put so tilting
// never changes the next pointer measurement or moves a click target.
export function PointerLight() {
  const light = useRef<HTMLDivElement>(null);
  const reduced = useReducedMotion();
  const { status } = useAuth();
  const { pathname } = useLocation();

  useEffect(() => {
    const glow = light.current;
    if (!glow || reduced || !matchMedia("(any-pointer: fine)").matches) return;
    const artwork = Array.from(document.querySelectorAll<HTMLElement>(
      ".orbit-frame, .story figure, .workspace-art",
    ));
    let frame = 0;
    let x = 0, y = 0;
    let visible = false;

    const draw = () => {
      frame = 0;
      const centers = artwork.map(el => el.getBoundingClientRect());
      glow.style.opacity = visible ? "1" : "0";
      glow.style.transform = `translate3d(${x}px,${y}px,0) translate(-50%,-50%)`;
      glow.style.setProperty("--hue", String(75 + 128*x/innerWidth + 32*y/innerHeight));
      artwork.forEach((el, i) => {
        const rect = centers[i];
        const dx = x - rect.left - rect.width/2;
        const dy = y - rect.top - rect.height/2;
        const radius = Math.max(260, rect.width * .84);
        const pull = visible ? 1 / (1 + (Math.hypot(dx, dy)/radius)**4) : 0;
        const strength = el.matches(".workspace-art") ? 16 : 57;
        const u = dx * pull / radius, v = dy * pull / radius;
        el.style.setProperty("--pull-x", u*strength + "px");
        el.style.setProperty("--pull-y", v*strength + "px");
        el.style.setProperty("--tilt-x", -v*18 + "deg");
        el.style.setProperty("--tilt-y", u*21 + "deg");
      });
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(draw);
    };
    const move = (e: PointerEvent) => {
      x = e.clientX;
      y = e.clientY;
      visible = e.pointerType !== "touch";
      schedule();
    };
    const hide = () => { visible = false; schedule(); };
    window.addEventListener("pointermove", move, { passive: true });
    window.addEventListener("scroll", schedule, { passive: true });
    document.documentElement.addEventListener("pointerleave", hide);
    window.addEventListener("blur", hide);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("pointermove", move);
      window.removeEventListener("scroll", schedule);
      document.documentElement.removeEventListener("pointerleave", hide);
      window.removeEventListener("blur", hide);
      glow.style.opacity = "0";
      artwork.forEach(el => {
        for (const name of ["--pull-x", "--pull-y", "--tilt-x", "--tilt-y"]) {
          el.style.removeProperty(name);
        }
      });
    };
  }, [pathname, reduced, status]);

  return <div ref={light} className="pointer-light" aria-hidden="true" />;
}
