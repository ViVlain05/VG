import { useEffect, useRef, useState } from "react"
import { BaseBoxShapeUtil, HTMLContainer, T, atom, useEditor, useValue } from "tldraw"
import { Icon } from "./icons.jsx"

/* Files on the board: a link to the original on disk (never copied). An unplugged disk → the saved thumbnail,
   blurred, with a red «!» (hover: «Диск … отключён»).
   Video / audio: one click plays right on the card (a thin line shows how far), another click pauses; dragging
   never plays. Double-click → the big player with «Вырезать кусок». Documents: double-click → a preview. */
export const missingAtom = atom("vg-missing", {})
export const viewerAtom = atom("vg-viewer", null)
export const playAtom = atom("vg-play", {})            // {id, on} — the one card playing in place
export const boardRef = { id: "" }

let clickT = 0
export function cancelClickPlay() { clearTimeout(clickT); clickT = 0 }

export class VgMediaUtil extends BaseBoxShapeUtil {
  static type = "vgmedia"
  static props = {
    w: T.number, h: T.number, path: T.string, kind: T.string, name: T.string,
    src: T.string, thumb: T.string, duration: T.number,
  }
  getDefaultProps() {
    return { w: 320, h: 180, path: "", kind: "image", name: "", src: "", thumb: "", duration: 0 }
  }
  isAspectRatioLocked() { return true }
  canEdit() { return true }          // «editing» = open the big viewer (a plain double-click would make a text shape)
  onClick(shape) {                   // a click without a drag; waits a moment so a double-click doesn't play+pause
    const k = shape.props.kind
    if ((k !== "video" && k !== "audio") || missingAtom.get()[shape.props.path]) return
    cancelClickPlay()
    clickT = setTimeout(() => {
      clickT = 0
      const cur = playAtom.get()
      playAtom.set(cur.id === shape.id ? { id: shape.id, on: !cur.on } : { id: shape.id, on: true })
    }, 260)
  }
  component(shape) { return <VgMedia shape={shape} /> }
  getIndicatorPath(shape) {
    // An explicit outline: Safari's Path2D.roundRect starts without a moveTo, and tldraw batches every outline into one
    // path — the selection then drew lines from a far point to the shapes («треугольник», 2026-12-21).
    const { w, h } = shape.props, r = Math.min(6, w / 2, h / 2)
    const p = new Path2D()
    p.moveTo(r, 0)
    p.lineTo(w - r, 0); p.arcTo(w, 0, w, r, r)
    p.lineTo(w, h - r); p.arcTo(w, h, w - r, h, r)
    p.lineTo(r, h); p.arcTo(0, h, 0, h - r, r)
    p.lineTo(0, r); p.arcTo(0, 0, r, 0, r)
    p.closePath()
    return p
  }
}

const fmt = (s) => {
  s = Math.round(s || 0)
  return s ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : ""
}
const extOf = (n) => ((n || "").split(".").pop() || "").toUpperCase().slice(0, 4)

/* the card plays itself: video (or audio) element + a thin progress line */
function InPlace({ shape, on }) {
  const p = shape.props
  const ref = useRef(null)
  const [pct, setPct] = useState(0)
  useEffect(() => {
    const v = ref.current
    if (!v) return
    if (on) v.play().catch(() => {})
    else v.pause()
  }, [on])
  useEffect(() => {
    let raf = 0
    const tick = () => {
      const v = ref.current
      if (v && v.duration) setPct(v.currentTime / v.duration)
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [])
  const ended = () => { playAtom.set({ id: shape.id, on: false }); if (ref.current) ref.current.currentTime = 0 }
  return (
    <>
      {p.kind === "video"
        ? <video ref={ref} className="vgm-fill" src={p.src} poster={p.thumb || undefined} playsInline onEnded={ended} />
        : <audio ref={ref} src={p.src} onEnded={ended} />}
      <div className="vgm-prog"><i style={{ width: `${pct * 100}%` }} /></div>
    </>
  )
}

function VgMedia({ shape }) {
  const editor = useEditor()
  const p = shape.props
  const miss = useValue("vgm-miss", () => missingAtom.get()[p.path] || "", [p.path])
  const play = useValue("vgm-play", () => { const c = playAtom.get(); return c.id === shape.id ? (c.on ? 2 : 1) : 0 }, [shape.id])
  const editing = useValue("vgm-ed", () => editor.getEditingShapeId() === shape.id, [editor, shape.id])
  useEffect(() => {
    if (!editing) return
    cancelClickPlay()
    if (playAtom.get().id) playAtom.set({})
    editor.setEditingShape(null)
    editor.setCurrentTool("select")
    if (miss) return
    if (p.kind === "doc" && window.VG?.docview) window.VG.docview.open({ b: boardRef.id, path: p.path, name: p.name })
    else viewerAtom.set({ ...p })
  }, [editing])                                    // eslint-disable-line react-hooks/exhaustive-deps
  let body
  if (miss) {
    body = (
      <>
        {p.thumb ? <img className="vgm-fill vgm-blur" src={p.thumb} draggable={false} alt="" />
          : <div className="vgm-fill vgm-blank" />}
        <div className="vgm-miss" title={miss}>!</div>
      </>
    )
  } else if (p.kind === "image") {
    body = <img className="vgm-fill" src={p.src} draggable={false} alt="" />
  } else if (p.kind === "video") {
    body = (
      <>
        {play ? <InPlace shape={shape} on={play === 2} />
          : p.thumb ? <img className="vgm-fill" src={p.thumb} draggable={false} alt="" />
            : <video className="vgm-fill" src={p.src} preload="metadata" muted playsInline />}
        {play !== 2 && p.duration > 0 && <div className="vgm-badge"><Icon name="play" size={11} />{fmt(p.duration)}</div>}
      </>
    )
  } else if (p.kind === "doc" && p.thumb) {
    body = (
      <>
        <img className="vgm-fill vgm-page" src={p.thumb} draggable={false} alt="" />
        <div className="vgm-docbar"><b>{extOf(p.name)}</b><span>{p.name}</span></div>
      </>
    )
  } else {
    body = (
      <div className="vgm-file">
        <div className="vgm-ico">
          <Icon name={p.kind === "audio" ? (play === 2 ? "pause" : "audio") : "file"} size={26} />
          {p.kind !== "audio" && <b>{extOf(p.name)}</b>}
        </div>
        <span className="vgm-name">{p.name}</span>
        {p.kind === "audio" && play > 0 && <InPlace shape={shape} on={play === 2} />}
      </div>
    )
  }
  const hint = p.kind === "video" || p.kind === "audio" ? "Клик — играть / пауза · двойной клик — плеер"
    : "Двойной клик — открыть"
  return (
    <HTMLContainer className={"vgm k-" + p.kind + (miss ? " is-miss" : "") + (play ? " is-play" : "")}
      title={miss ? `${miss}\n${p.path}` : `${p.name}\n${hint}`} style={{ width: p.w, height: p.h }}>
      {body}
    </HTMLContainer>
  )
}

const post = (url, body) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
  .then(r => r.json()).catch(() => ({ ok: false }))
const TEXTY = ["doc", "docx", "rtf", "txt", "md", "odt", "csv"]
const q = (v) => `b=${encodeURIComponent(boardRef.id)}&p=${encodeURIComponent(v.path)}`

/* «Вырезать кусок» under the big player: set start / end from the playhead, save the piece next to the board */
function Trim({ v, vid }) {
  const [a, setA] = useState(0)
  const [z, setZ] = useState(v.duration || 0)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState("")
  const now = () => vid.current?.currentTime || 0
  const save = async () => {
    setBusy(true); setMsg("Режу…")
    const r = await post(`/api/board/${boardRef.id}/clip`, { path: v.path, start: a, end: z || vid.current?.duration || 0 })
    setBusy(false); setMsg(r.ok ? "Готово — показал в Finder" : (r.error || "Не получилось"))
  }
  const t = (s) => `${Math.floor(s / 60)}:${(s % 60).toFixed(1).padStart(4, "0")}`
  return (
    <div className="vgv-trim">
      <span>Начало <b>{t(a)}</b></span>
      <button onClick={() => setA(now())}>⌜ отсюда</button>
      <span>Конец <b>{t(z || 0)}</b></span>
      <button onClick={() => setZ(now())}>досюда ⌟</button>
      <button className="vgv-go" disabled={busy} onClick={save}>Сохранить кусок</button>
      {msg && <small>{msg}</small>}
    </div>
  )
}

/* the big viewer: video player (+ simple editing), audio, image, document preview. Esc / a click outside closes */
export function Viewer() {
  const v = useValue("vg-viewer", () => viewerAtom.get(), [])
  const vid = useRef(null)
  const [tool, setTool] = useState("")
  useEffect(() => { setTool("") }, [v])
  useEffect(() => {
    if (!v) return
    const k = (e) => { if (e.key === "Escape") { e.stopPropagation(); viewerAtom.set(null) } }
    window.addEventListener("keydown", k, true)
    return () => window.removeEventListener("keydown", k, true)
  }, [v])
  if (!v) return null
  const ext = (v.name.split(".").pop() || "").toLowerCase()
  let body
  if (v.kind === "video") body = <video ref={vid} src={v.src} poster={v.thumb || undefined} controls autoPlay playsInline />
  else if (v.kind === "audio") body = <div className="vgv-audio"><Icon name="audio" size={40} /><b>{v.name}</b><audio src={v.src} controls autoPlay /></div>
  else if (v.kind === "image") body = <img src={v.src} alt="" />
  else if (v.kind === "doc" && ext === "pdf") body = <iframe className="vgv-doc" src={v.src} title={v.name} />
  else if (v.kind === "doc" && TEXTY.includes(ext)) body = <iframe className="vgv-doc" src={`/api/board/preview?${q(v)}`} title={v.name} />
  else if (v.kind === "doc") body = <div className="vgv-docimg"><img src={`/api/board/${boardRef.id}/big?${q(v)}`} alt="" /></div>
  else body = <div className="vgv-audio"><Icon name="file" size={40} /><b>{v.name}</b></div>
  const canOpen = v.kind === "doc" || v.kind === "file"
  return (
    <div className="vgv" onPointerDown={e => { e.stopPropagation(); if (e.target === e.currentTarget) viewerAtom.set(null) }}>
      <div className={"vgv-box k-" + v.kind}>
        {body}
        {v.kind === "video" && (
          <div className="vgv-tools">
            <button className={tool === "trim" ? "on" : ""} onClick={() => setTool(t => t === "trim" ? "" : "trim")}>
              <Icon name="scissors" size={16} />Вырезать кусок</button>
            <button disabled title="Скоро"><Icon name="text" size={16} />Текст</button>
            <button disabled title="Скоро"><Icon name="shapes" size={16} />Фигуры</button>
          </div>
        )}
        {v.kind === "video" && tool === "trim" && <Trim v={v} vid={vid} />}
        <div className="vgv-bar">
          <span title={v.path}>{v.name}</span>
          {canOpen && <button title="Открыть в приложении (редактировать)" onClick={() => post("/api/board/open-file", { path: v.path })}><Icon name="open" size={16} /></button>}
          <button title="Показать в Finder" onClick={() => post("/api/board/reveal-file", { path: v.path })}><Icon name="folder" size={16} /></button>
          <button title="Закрыть  Esc" onClick={() => viewerAtom.set(null)}><Icon name="close" size={16} /></button>
        </div>
      </div>
    </div>
  )
}
