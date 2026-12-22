import { createShapeId, toRichText } from "tldraw"

const MAX = 420           // a dropped file lands at most this big (page units); originals stay full size inside

/** Where new things go: the drop / paste point when the browser gave one, else the middle of the view. */
export function dropPoint(editor, point) {
  const vb = editor.getViewportPageBounds()
  return point && vb.containsPoint(point) ? { x: point.x, y: point.y } : { x: vb.center.x, y: vb.center.y }
}

/** Media items from /api/board/<id>/link|upload -> vgmedia shapes in a row around `at`. */
export function placeMedia(editor, items, at) {
  if (!items?.length) return
  const sizes = items.map(it => {
    const k = Math.min(1, MAX / Math.max(it.w || 1, it.h || 1))
    const file = it.kind === "audio" || it.kind === "file" || (it.kind === "doc" && !it.thumb)
    if (file) return { w: 200, h: 136 }
    if (it.kind === "doc") {                       // a page preview, document-sized
      const d = 240 / Math.max(it.w || 1, 1)
      return { w: 240, h: Math.min(360, Math.round((it.h || 320) * d)) }
    }
    return { w: Math.round((it.w || 320) * k), h: Math.round((it.h || 180) * k) }
  })
  const gap = 24
  const total = sizes.reduce((s, z) => s + z.w, 0) + gap * (sizes.length - 1)
  let x = at.x - total / 2
  const ids = []
  editor.run(() => {
    items.forEach((it, i) => {
      const id = createShapeId()
      ids.push(id)
      editor.createShape({
        id, type: "vgmedia", parentId: editor.getCurrentPageId(), x, y: at.y - sizes[i].h / 2,
        props: { w: sizes[i].w, h: sizes[i].h, path: it.path, kind: it.kind, name: it.name, src: it.src,
          thumb: it.thumb || "", duration: it.duration || 0 },
      })
      x += sizes[i].w + gap
    })
  })
  editor.select(...ids)
}

export function createFrame(editor, w, h, name) {
  const c = editor.getViewportPageBounds().center
  const id = createShapeId()
  editor.createShape({ id, type: "frame", parentId: editor.getCurrentPageId(), x: c.x - w / 2, y: c.y - h / 2, props: { w, h, name } })
  editor.select(id)
  editor.setCurrentTool("select")
  return id
}

export function addStickies(editor, items, title, near) {
  if (!items?.length) return
  const cols = Math.min(4, Math.max(1, Math.ceil(Math.sqrt(items.length))))
  const S = 200, G = 24, PAD = 40, HEAD = title ? 30 : 0
  const rows = Math.ceil(items.length / cols)
  const fw = cols * S + (cols - 1) * G + PAD * 2, fh = rows * S + (rows - 1) * G + PAD * 2 + HEAD
  const base = near || editor.getViewportPageBounds().center
  const fx = base.x - fw / 2, fy = base.y - fh / 2
  const ids = []
  editor.run(() => {
    let parentId
    if (title) {
      parentId = createShapeId()
      editor.createShape({ id: parentId, type: "frame", parentId: editor.getCurrentPageId(), x: fx, y: fy, props: { w: fw, h: fh, name: title } })
      ids.push(parentId)
    }
    items.forEach((it, i) => {
      const id = createShapeId()
      const col = i % cols, row = Math.floor(i / cols)
      const x = PAD + col * (S + G), y = PAD + HEAD + row * (S + G)
      editor.createShape({
        id, type: "note", parentId: parentId || editor.getCurrentPageId(), x: parentId ? x : fx + x, y: parentId ? y : fy + y,
        props: { richText: toRichText(String(it.text || "")), color: it.color || "yellow" },
      })
      if (!parentId) ids.push(id)
    })
  })
  editor.select(...ids)
  zoomToSel(editor)
}

/* ----------------------------------------------------------------- templates */
const frameRow = (editor, names, w, h, gap = 48) => {
  const c = editor.getViewportPageBounds().center
  const total = names.length * w + (names.length - 1) * gap
  const ids = []
  editor.run(() => {
    names.forEach((n, i) => {
      const id = createShapeId()
      ids.push(id)
      editor.createShape({ id, type: "frame", parentId: editor.getCurrentPageId(), x: c.x - total / 2 + i * (w + gap), y: c.y - h / 2, props: { w, h, name: n } })
    })
  })
  editor.select(...ids)
  zoomToSel(editor)
  editor.setCurrentTool("select")
}

/* zoom to what was just made, keeping clear of the toolbar on the left and the bars on top / bottom */
export function zoomToSel(editor) {
  const b = editor.getSelectionPageBounds()
  if (!b) return
  editor.zoomToBounds(b, { inset: 110, targetZoom: 1,animation: { duration: 320 } })
}

export const TEMPLATES = [
  { key: "kanban", label: "Канбан", sub: "Идеи → Готово", icon: "table",
    run: (ed) => frameRow(ed, ["Идеи", "Сценарий", "Монтаж", "Правки", "Готово"], 320, 760) },
  { key: "week", label: "Контент-план на неделю", sub: "Пн — Вс", icon: "board",
    run: (ed) => frameRow(ed, ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"], 260, 620, 32) },
  { key: "reels", label: "Сетка рилсов", sub: "6 кадров 9:16", icon: "reel",
    run: (ed) => frameRow(ed, ["Рилс 1", "Рилс 2", "Рилс 3", "Рилс 4", "Рилс 5", "Рилс 6"], 270, 480, 40) },
  { key: "script", label: "Сценарий рилса", sub: "Хук · Суть · Призыв", icon: "note",
    run: (ed) => addStickies(ed, [
      { text: "Хук (0–3 с): чем зацепить", color: "orange" },
      { text: "Проблема / контекст", color: "yellow" },
      { text: "Суть / решение", color: "light-green" },
      { text: "Доказательство / пример", color: "light-blue" },
      { text: "Призыв к действию", color: "violet" },
    ], "Сценарий рилса") },
  { key: "mood", label: "Мудборд", sub: "референсы и стиль", icon: "media",
    run: (ed) => frameRow(ed, ["Мудборд — референсы", "Цвет и шрифты", "Кадры и ракурсы"], 640, 480) },
]

export const FRAMES = [
  { label: "9:16", sub: "рилс, сторис", w: 360, h: 640 },
  { label: "16:9", sub: "YouTube", w: 640, h: 360 },
  { label: "1:1", sub: "квадрат", w: 480, h: 480 },
  { label: "4:5", sub: "пост", w: 432, h: 540 },
]

/* plain text of selected (or all) shapes — context for the ✦ AI */
export function boardText(editor, renderPlain, limit = 9000) {
  const sel = editor.getSelectedShapes()
  const shapes = sel.length ? sel : []
  const out = []
  const walk = (s) => {
    const p = s.props || {}
    let t = ""
    if (p.richText) { try { t = renderPlain(editor, p.richText) } catch {} }
    if (s.type === "frame" && p.name) t = `[${p.name}]`
    if (s.type === "vgmedia") t = `(${p.kind}: ${p.path})`
    if (t && t.trim()) out.push(t.trim())
    editor.getSortedChildIdsForParent(s.id).forEach(id => { const c = editor.getShape(id); if (c) walk(c) })
  }
  shapes.forEach(walk)
  let s = out.join("\n")
  if (s.length > limit) s = s.slice(0, limit) + "…"
  return s
}
