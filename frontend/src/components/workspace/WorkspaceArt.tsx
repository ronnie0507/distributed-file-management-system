import { useId } from "react";
import { type LucideIcon } from "lucide-react";
import { DataOrbit } from "../DataOrbit";

// Each destination has a different wave profile. Paths remain fixed while
// short pulses follow their curves, so text and controls never shift.
export function WorkspaceArt({ icon: Icon, index, paused }: {
  icon: LucideIcon;
  index: number;
  paused: boolean;
}) {
  const gradient = useId();
  const bend = 35 * Math.sin(index * 2);
  return (
    <div className="workspace-art" aria-hidden="true">
      <svg viewBox="0 0 640 240" preserveAspectRatio="none" fill="none">
        <defs>
          <linearGradient id={gradient}>
            <stop stopColor="#57f7c7" stopOpacity="0" />
            <stop offset=".42" stopColor="#59efbf" />
            <stop offset=".72" stopColor="#caff44" />
            <stop offset="1" stopColor="#efff8f" />
          </linearGradient>
        </defs>
        {Array.from({ length: 36 }, (_, i) => {
          const offset = i - 18;
          const path = `M0 ${180+offset*2} C180 ${190+bend-offset*6} 240 ${-40+offset*7} 380 ${120+offset*2} S560 ${225-bend-offset*9} 660 ${55+offset*4}`;
          return (
            <g key={i}>
              <path d={path} stroke={`url(#${gradient})`} opacity={i % 6 ? .27 : .6} strokeWidth=".8" />
              {i % 5 === 0 && (
                <path className="signal" d={path} pathLength="100" stroke="#deff9c"
                  strokeLinecap="round" strokeDasharray=".35 99.65"
                  style={{ animationDelay: `${-i*.39}s` }} />
              )}
            </g>
          );
        })}
      </svg>
      <div className="workspace-emblem">
        {index === 0 && <DataOrbit paused={paused} />}
        <Icon strokeWidth={1.4} />
      </div>
    </div>
  );
}
