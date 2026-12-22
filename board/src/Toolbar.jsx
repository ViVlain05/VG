import { useEffect, useLayoutEffect, useRef, useState } from "react"
import { DefaultColorStyle, DefaultSizeStyle, GeoShapeGeoStyle, createShapeId, toRichText, useEditor, useValue } from "tldraw"
import { Icon } from "./icons.jsx"
import { createFrame, FRAMES, TEMPLATES } from "./actions.js"
import { NOTE_SWATCH } from "./theme.js"

/* Left toolbar in the Miro manner: ✦ on its own, the tools in one tall pill (shapes / pen / frames / templates /
   stickers open a side panel), undo-redo in a pill below. Stickers, text, shapes and frames can also be dragged
   straight onto the board. Each kind of tool remembers its own colour (stickers yellow, pen black…). */
const NOTE_COLORS = ["yellow", "orange", "light-green", "green", "light-blue", "blue", "light-violet", "violet",
  "light-red", "red", "grey", "white"]
const PEN_COLORS = ["black", "grey", "red", "orange", "yellow", "green", "blue", "violet"]
const SWATCH = {
  black: "#1d1d1d", grey: "#9fa8b2", "light-violet": "#e085f4", violet: "#ae3ec9", blue: "#4465e9",
  "light-blue": "#4ba1f1", yellow: "#f1ac4b", orange: "#e16919", green: "#099268", "light-green": "#4cb05e",
  "light-red": "#f87777", red: "#e03131", white: "#ffffff",
}
const GEOS = [["rectangle", "rect", "Прямоугольник"], ["ellipse", "ellipse", "Круг"], ["triangle", "triangle", "Треугольник"],
  ["diamond", "diamond", "Ромб"], ["star", "star", "Звезда"], ["hexagon", "hexagon", "Шестиугольник"],
  ["cloud", "cloud", "Облако"], ["heart", "heart", "Сердце"], ["arrow-right", "arrowShape", "Стрелка-фигура"]]
const PENS = [["draw", "pen", "Ручка"], ["highlight", "marker", "Маркер"], ["eraser", "eraser", "Ластик"],
  ["laser", "laser", "Лазерная указка"]]
const SIZES = [["s", 4], ["m", 7], ["l", 11], ["xl", 15]]
const GROUP = (id) => (id === "note" ? "note" : id === "draw" || id === "highlight" ? "pen" : "shape")
const DEF_COLOR = { note: "yellow", pen: "black", shape: "black" }
const getColor = (g) => localStorage.getItem("vg.board.color." + g) || DEF_COLOR[g]
const putColor = (g, c) => localStorage.setItem("vg.board.color." + g, c)

function Btn({ icon, title, on, onClick, onPointerDown, disabled, children, kbd }) {
  return (
    <button className={"vgt-b" + (on ? " on" : "")} title={title + (kbd ? `  ${kbd}` : "")} onClick={onClick}
      onPointerDown={onPointerDown} disabled={disabled} aria-label={title}>
      {children || <Icon name={icon} />}
    </button>
  )
}

/* ---- drag a tool onto the board ---- */
function makeOnBoard(editor, kind, data, p) {
  const id = createShapeId()
  const page = editor.getCurrentPageId()
  editor.run(() => {
    if (kind === "note") {
      editor.createShape({ id, type: "note", parentId: page, x: p.x - 100, y: p.y - 100,
        props: { color: data.color, richText: toRichText("") } })
    } else if (kind === "text") {
      editor.createShape({ id, type: "text", parentId: page, x: p.x - 8, y: p.y - 16, props: { richText: toRichText("") } })
    } else if (kind === "geo") {
      editor.createShape({ id, type: "geo", parentId: page, x: p.x - 90, y: p.y - 90, props: { geo: data.geo, w: 180, h: 180 } })
    } else if (kind === "frame") {
      editor.createShape({ id, type: "frame", parentId: page, x: p.x - data.w / 2, y: p.y - data.h / 2,
        props: { w: data.w, h: data.h, name: data.label } })
    }
  })
  editor.setCurrentTool("select")
  editor.select(id)
  if (kind === "note" || kind === "text") {
    try { editor.setEditingShape(id); editor.setCurrentTool("select.editing_shape") } catch {}
  }
}

const GHOST = {
  note: (d) => `<div class="g-note" style="background:${NOTE_SWATCH[d.color] || "#fff6a3"}"></div>`,
  text: () => `<div class="g-text">Текст</div>`,
  geo: () => `<div class="g-geo"></div>`,
  frame: (d) => `<div class="g-frame" style="aspect-ratio:${d.w}/${d.h}"></div>`,
}

export function Toolbar({ aiOpen, onAi, onMedia }) {
  const editor = useEditor()
  const tool = useValue("vgt-tool", () => editor.getCurrentToolId(), [editor])
  const canUndo = useValue("vgt-u", () => editor.getCanUndo(), [editor])
  const canRedo = useValue("vgt-r", () => editor.getCanRedo(), [editor])
  const geo = useValue("vgt-geo", () => editor.getStyleForNextShape(GeoShapeGeoStyle), [editor])
  const color = useValue("vgt-c", () => editor.getStyleForNextShape(DefaultColorStyle), [editor])
  const size = useValue("vgt-s", () => editor.getStyleForNextShape(DefaultSizeStyle), [editor])
  const [fly, setFly] = useState(null)
  const hl = (isTool, key) => (fly && fly !== "ai" ? fly === key : isTool)
  const [flyTop, setFlyTop] = useState(0)
  const [noteColor, setNoteColor] = useState(getColor("note"))
  const [penTool, setPenTool] = useState("draw")
  const ref = useRef(null)
  const flyRef = useRef(null)
  const dragged = useRef(false)

  useEffect(() => {                                  // a click elsewhere closes the side panel
    if (!fly) return
    const h = (e) => { if (!ref.current?.contains(e.target)) setFly(null) }
    window.addEventListener("pointerdown", h, true)
    return () => window.removeEventListener("pointerdown", h, true)
  }, [fly])
  useLayoutEffect(() => {                            // keep the side panel inside the board (opens upward near the bottom)
    const f = flyRef.current, box = ref.current?.parentElement
    if (!f || !box) return
    const vgtTop = ref.current.offsetTop, H = box.clientHeight
    f.style.maxHeight = (H - 24) + "px"
    const max = H - vgtTop - f.offsetHeight - 12
    f.style.top = Math.max(-vgtTop + 12, Math.min(flyTop, max)) + "px"
  })

  const use = (id) => {                              // each tool group keeps its own colour
    const from = GROUP(editor.getCurrentToolId()), to = GROUP(id)
    if (from !== to) {
      putColor(from, editor.getStyleForNextShape(DefaultColorStyle))
      editor.setStyleForNextShapes(DefaultColorStyle, to === "note" ? noteColor : getColor(to))
    }
    editor.setCurrentTool(id)
  }
  const toggle = (name, e) => {
    const b = e?.currentTarget, r = ref.current?.getBoundingClientRect()
    if (b && r) setFlyTop(Math.max(0, b.getBoundingClientRect().top - r.top - 8))
    setFly(f => (f === name ? null : name))
  }
  const wasDrag = () => { if (dragged.current) { dragged.current = false; return true } return false }
  const style = (st, v) => { editor.setStyleForNextShapes(st, v); if (editor.getSelectedShapeIds().length) editor.setStyleForSelectedShapes(st, v) }
  const pickNote = (c) => {
    setNoteColor(c); putColor("note", c)
    editor.setStyleForNextShapes(DefaultColorStyle, c)
    if (editor.getSelectedShapes().some(s => s.type === "note")) editor.setStyleForSelectedShapes(DefaultColorStyle, c)
    editor.setCurrentTool("note")
  }

  const startDrag = (e, kind, data) => {
    if (e.button !== 0) return
    const sx = e.clientX, sy = e.clientY
    let ghost = null
    dragged.current = false
    const move = (ev) => {
      if (!ghost && Math.hypot(ev.clientX - sx, ev.clientY - sy) < 6) return
      if (!ghost) {
        dragged.current = true
        ghost = document.createElement("div")
        ghost.className = "vgt-ghost"
        ghost.innerHTML = GHOST[kind](data)
        ref.current.appendChild(ghost)
      }
      ghost.style.left = ev.clientX + "px"
      ghost.style.top = ev.clientY + "px"
    }
    const up = (ev) => {
      window.removeEventListener("pointermove", move)
      window.removeEventListener("pointerup", up)
      if (!ghost) return
      ghost.remove()
      setFly(null)
      const over = document.elementFromPoint(ev.clientX, ev.clientY)
      if (over && !over.closest(".vgt, .vgtop, .vgzoom, .vgai, .tlui-style-panel"))
        makeOnBoard(editor, kind, data, editor.screenToPage({ x: ev.clientX, y: ev.clientY }))
      setTimeout(() => { dragged.current = false }, 50)
    }
    window.addEventListener("pointermove", move)
    window.addEventListener("pointerup", up)
  }

  const penIcon = (PENS.find(p => p[0] === penTool) || PENS[0])[1]
  const isPen = ["draw", "highlight", "eraser", "laser"].includes(tool)
  const geoIcon = (GEOS.find(g => g[0] === geo) || GEOS[0])[1]
  const flyStyle = { top: flyTop }

  return (
    <div className="vgt" ref={ref} onPointerDown={e => e.stopPropagation()}>
      <div className="vgt-pill vgt-ai">
        <Btn icon="sparkle" title="ИИ на доске" on={aiOpen} onClick={onAi} />
      </div>
      <div className="vgt-pill vgt-tools">
        {/* one highlight at a time: an open menu wins over the current tool */}
        <Btn icon="cursor" title="Выделение" kbd="V" on={hl(tool === "select")} onClick={() => { setFly(null); use("select") }} />
        <Btn icon="hand" title="Перемещение (или зажми пробел)" kbd="H" on={hl(tool === "hand")} onClick={() => { setFly(null); use("hand") }} />
        <Btn icon="template" title="Шаблоны" on={hl(false, "tpl")} onClick={(e) => toggle("tpl", e)} />
        <Btn icon="note" title="Стикер — кликни по доске или перетащи" kbd="N" on={hl(tool === "note", "note")}
          onPointerDown={(e) => startDrag(e, "note", { color: noteColor })}
          onClick={(e) => { if (wasDrag()) return; use("note"); toggle("note", e) }} />
        <Btn icon="text" title="Текст — кликни по доске или перетащи" kbd="T" on={hl(tool === "text")}
          onPointerDown={(e) => startDrag(e, "text", {})}
          onClick={() => { if (wasDrag()) return; setFly(null); use("text") }} />
        <Btn icon={["geo", "arrow", "line"].includes(tool) ? (tool === "geo" ? geoIcon : tool) : "shapes"} title="Фигуры и линии"
          on={hl(["geo", "arrow", "line"].includes(tool), "shapes")} onClick={(e) => toggle("shapes", e)} />
        <Btn icon={isPen ? penIcon : "pen"} title="Карандаш" kbd="D" on={hl(isPen, "pen")}
          onClick={(e) => { if (!isPen) use(penTool); toggle("pen", e) }} />
        <Btn icon="frame" title="Фрейм" kbd="F" on={hl(tool === "frame", "frame")} onClick={(e) => toggle("frame", e)} />
        <i className="vgt-sep" />
        <Btn icon="media" title="Фото, видео, файлы" onClick={() => { setFly(null); onMedia() }} />
        <Btn icon="plus" title="Ещё" on={hl(false, "more")} onClick={(e) => toggle("more", e)} />
      </div>
      <div className="vgt-pill">
        <Btn icon="undo" title="Отменить" kbd="⌘Z" disabled={!canUndo} onClick={() => editor.undo()} />
        <Btn icon="redo" title="Повторить" kbd="⇧⌘Z" disabled={!canRedo} onClick={() => editor.redo()} />
      </div>

      {fly === "note" && (
        <div className="vgt-fly" style={flyStyle} ref={flyRef}>
          <div className="vgf-h">Стикеры</div>
          <div className="vgf-colors c4">
            {NOTE_COLORS.map(c => (
              <button key={c} className={"vgf-note" + (noteColor === c ? " on" : "")} style={{ background: NOTE_SWATCH[c] }}
                title="Кликни — цвет по умолчанию · перетащи — стикер на доску"
                onPointerDown={(e) => startDrag(e, "note", { color: c })}
                onClick={() => { if (wasDrag()) return; pickNote(c) }} />
            ))}
          </div>
          <div className="vgf-hint">Перетащи стикер на доску или кликни по доске. Выбранный цвет остаётся по умолчанию.</div>
        </div>
      )}
      {fly === "shapes" && (
        <div className="vgt-fly" style={flyStyle} ref={flyRef}>
          <div className="vgf-grid">
            {GEOS.map(([g, ic, t]) => (
              <Btn key={g} icon={ic} title={t + " — кликни или перетащи"} on={tool === "geo" && geo === g}
                onPointerDown={(e) => startDrag(e, "geo", { geo: g })}
                onClick={() => { if (wasDrag()) return; editor.setStyleForNextShapes(GeoShapeGeoStyle, g); use("geo"); setFly(null) }} />
            ))}
          </div>
          <i className="vgf-sep" />
          <div className="vgf-grid">
            <Btn icon="arrow" title="Стрелка-связка" kbd="A" on={tool === "arrow"} onClick={() => { use("arrow"); setFly(null) }} />
            <Btn icon="line" title="Линия" kbd="L" on={tool === "line"} onClick={() => { use("line"); setFly(null) }} />
          </div>
        </div>
      )}
      {fly === "pen" && (
        <div className="vgt-fly vgf-pen" style={flyStyle} ref={flyRef}>
          <div className="vgf-grid g4">
            {PENS.map(([t, ic, name]) => (
              <Btn key={t} icon={ic} title={name} on={tool === t} onClick={() => { setPenTool(t); use(t) }} />
            ))}
          </div>
          <i className="vgf-sep" />
          <div className="vgf-grid g4">
            {SIZES.map(([s, d]) => (
              <button key={s} className={"vgf-size" + (size === s ? " on" : "")} title={"Толщина " + s.toUpperCase()}
                onClick={() => style(DefaultSizeStyle, s)}><i style={{ width: d, height: d }} /></button>
            ))}
          </div>
          <i className="vgf-sep" />
          <div className="vgf-grid g4">
            {PEN_COLORS.map(c => (
              <button key={c} className={"vgf-dot" + (color === c ? " on" : "")} title={c}
                onClick={() => { style(DefaultColorStyle, c); putColor("pen", c) }}><i style={{ background: SWATCH[c] }} /></button>
            ))}
          </div>
        </div>
      )}
      {fly === "frame" && (
        <div className="vgt-fly vgf-list" style={flyStyle} ref={flyRef}>
          <div className="vgf-h">Фреймы</div>
          <button className="vgf-row" onClick={() => { use("frame"); setFly(null) }}>
            <Icon name="frame" size={18} /><b>Свой размер</b><small>нарисуй рамку</small></button>
          {FRAMES.map(f => (
            <button key={f.label} className="vgf-row" title="Кликни или перетащи на доску" onPointerDown={(e) => startDrag(e, "frame", f)}
              onClick={() => { if (wasDrag()) return; createFrame(editor, f.w, f.h, f.label); setFly(null) }}>
              <i className="vgf-ratio" style={{ aspectRatio: `${f.w}/${f.h}` }} /><b>{f.label}</b><small>{f.sub}</small></button>
          ))}
        </div>
      )}
      {fly === "tpl" && (
        <div className="vgt-fly vgf-list" style={flyStyle} ref={flyRef}>
          <div className="vgf-h">Шаблоны</div>
          {TEMPLATES.map(t => (
            <button key={t.key} className="vgf-row" onClick={() => { t.run(editor); setFly(null) }}>
              <Icon name={t.icon} size={18} /><b>{t.label}</b><small>{t.sub}</small></button>
          ))}
        </div>
      )}
      {fly === "more" && (
        <div className="vgt-fly vgf-list" style={flyStyle} ref={flyRef}>
          <div className="vgf-h">Скоро</div>
          {[["comment", "Комментарии"], ["table", "Таблица"], ["timer", "Таймер"], ["vote", "Голосование"],
            ["link", "Ссылка с превью"], ["reel", "Карточка рилса"]].map(([ic, t]) => (
            <button key={t} className="vgf-row off" disabled><Icon name={ic} size={18} /><b>{t}</b><small>скоро</small></button>
          ))}
        </div>
      )}
    </div>
  )
}
