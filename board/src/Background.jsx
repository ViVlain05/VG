import { useEditor, useValue } from "tldraw"
import { themeAtom } from "./theme.js"

/* Miro-like canvas: paper with a thin grid that adapts to zoom (small cells fade out when zoomed away,
   the next level fades in), so it never turns into noise. */
const LEVELS = [24, 120, 600]

export function MiroBackground() {
  const editor = useEditor()
  const cam = useValue("vgb-cam", () => editor.getCamera(), [editor])
  const th = useValue("vgb-th", () => themeAtom.get(), [])
  const z = cam.z
  const pats = LEVELS.map((s, i) => {
    const S = s * z
    const a = Math.max(0, Math.min(1, (S - 7) / 22)) * th.a
    const ox = ((cam.x * z) % S + S) % S
    const oy = ((cam.y * z) % S + S) % S
    return { id: "vgbg" + i, S, a, ox, oy }
  }).filter(p => p.a > 0.004 && p.S < 4000)
  return (
    <div className="vgb-bg" style={{ background: th.bg }}>
      <svg width="100%" height="100%">
        <defs>
          {pats.map(p => (
            <pattern key={p.id} id={p.id} width={p.S} height={p.S} x={p.ox} y={p.oy} patternUnits="userSpaceOnUse">
              <path d={`M ${p.S} 0 L 0 0 0 ${p.S}`} fill="none" stroke={`rgba(${th.line},${p.a})`} strokeWidth="1" />
            </pattern>
          ))}
        </defs>
        {pats.map(p => <rect key={p.id} width="100%" height="100%" fill={`url(#${p.id})`} />)}
      </svg>
    </div>
  )
}
