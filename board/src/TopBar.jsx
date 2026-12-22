import { useEffect, useRef, useState } from "react"
import { useEditor, useValue } from "tldraw"
import { Icon } from "./icons.jsx"
import { api, toast } from "./api.js"
import { THEMES, setTheme, themeAtom } from "./theme.js"

/* Top-left: ☰ (boards, new, rename, folder, export, theme) + the board's name (double-click to rename). */
export function TopBar({ board, boards, onOpen, onNew, onRenamed, onDeleted }) {
  const editor = useEditor()
  const th = useValue("vgtb-th", () => themeAtom.get(), [])
  const [open, setOpen] = useState(false)
  const [edit, setEdit] = useState(false)
  const [name, setName] = useState(board.name)
  const ref = useRef(null)
  useEffect(() => setName(board.name), [board.name])
  useEffect(() => {
    if (!open) return
    const h = (e) => { if (!ref.current?.contains(e.target)) setOpen(false) }
    window.addEventListener("pointerdown", h, true)
    return () => window.removeEventListener("pointerdown", h, true)
  }, [open])

  const rename = async () => {
    setEdit(false)
    const n = name.trim()
    if (!n || n === board.name) { setName(board.name); return }
    const r = await api(`/api/board/${board.id}/rename`, { name: n })
    if (r.ok) onRenamed(r.boards)
  }
  const exportPng = async () => {
    setOpen(false)
    const ids = editor.getSelectedShapeIds().length ? editor.getSelectedShapeIds() : [...editor.getCurrentPageShapeIds()]
    if (!ids.length) return toast("Доска пустая")
    try {
      const { blob } = await editor.toImage(ids, { format: "png", background: true, padding: 32, scale: 2 })
      const data = await new Promise(res => { const fr = new FileReader(); fr.onload = () => res(fr.result); fr.readAsDataURL(blob) })
      const r = await api(`/api/board/${board.id}/export`, { data })
      toast(r.ok ? "Сохранено в папку доски" : r.error || "Не получилось")
    } catch (e) { toast("Экспорт не получился: " + (e.message || e)) }
  }
  const del = async () => {
    setOpen(false)
    if (!confirm(`Убрать доску «${board.name}» в корзину? Она останется в папке Space/.trash, сами файлы не трогаются.`)) return
    const r = await api(`/api/board/${board.id}/delete`, {})
    if (r.ok) onDeleted(r.boards)
  }

  return (
    <div className="vgtop" ref={ref} onPointerDown={e => e.stopPropagation()}>
      <div className="vgtop-pill">
        <button className={"vgt-b sm" + (open ? " on" : "")} title="Меню" onClick={() => setOpen(o => !o)}><Icon name="menu" /></button>
        {edit ? (
          <input className="vgtop-name" autoFocus value={name} onChange={e => setName(e.target.value)} onBlur={rename}
            onKeyDown={e => { e.stopPropagation(); if (e.key === "Enter") e.currentTarget.blur(); if (e.key === "Escape") { setName(board.name); setEdit(false) } }} />
        ) : (
          <span className="vgtop-name" title="Двойной клик — переименовать" onDoubleClick={() => setEdit(true)}>{board.name}</span>
        )}
        {window.VG?.panes && (<>
          <i className="vgtop-sep" />
          <button className="vgt-b sm" title="Telegram рядом с доской — перетаскивай картинки" onClick={() => window.VG.panes.splitOpen("tg")}><Icon name="tg" /></button>
          <button className="vgt-b sm" title="Браузер рядом с доской — перетаскивай картинки" onClick={() => window.VG.panes.splitOpen("web")}><Icon name="globe" /></button>
        </>)}
      </div>
      {open && (
        <div className="vgmenu">
          <div className="vgf-h">Доски</div>
          <div className="vgmenu-boards">
            {boards.map(b => (
              <button key={b.id} className={"vgf-row" + (b.id === board.id ? " cur" : "")} onClick={() => { setOpen(false); onOpen(b.id) }}>
                <Icon name="board" size={18} /><b>{b.name}</b>{b.id === board.id && <Icon name="check" size={16} />}
              </button>
            ))}
          </div>
          <button className="vgf-row" onClick={() => { setOpen(false); onNew() }}><Icon name="plus" size={18} /><b>Новая доска</b></button>
          <i className="vgf-sep" />
          <button className="vgf-row" onClick={() => { setOpen(false); setEdit(true) }}><Icon name="edit" size={18} /><b>Переименовать</b></button>
          <button className="vgf-row" onClick={exportPng}><Icon name="export" size={18} /><b>Экспорт PNG</b><small>выделенное или всё</small></button>
          <button className="vgf-row" onClick={() => { setOpen(false); api(`/api/board/${board.id}/reveal`, {}) }}><Icon name="folder" size={18} /><b>Открыть папку доски</b></button>
          <div className="vgf-themes">
            {THEMES.map(t => (
              <button key={t.key} className={"vgf-theme" + (th.key === t.key ? " on" : "")} onClick={() => setTheme(editor, t.key)}>
                <i style={{ background: t.bg }} />{t.label}
              </button>
            ))}
          </div>
          <i className="vgf-sep" />
          <button className="vgf-row danger" onClick={del}><Icon name="trash" size={18} /><b>Удалить доску</b></button>
        </div>
      )}
    </div>
  )
}

/* Bottom-right: fit · − · zoom % · + */
export function ZoomBar() {
  const editor = useEditor()
  const z = useValue("vgz", () => editor.getZoomLevel(), [editor])
  const anim = { animation: { duration: 220 } }
  return (
    <div className="vgzoom" onPointerDown={e => e.stopPropagation()}>
      <button className="vgt-b sm" title="Показать всё" onClick={() => editor.zoomToFit(anim)}><Icon name="fit" /></button>
      <button className="vgt-b sm" title="Отдалить" onClick={() => editor.zoomOut(editor.getViewportScreenCenter(), anim)}><Icon name="minus" /></button>
      <button className="vgz-pct" title="100%" onClick={() => editor.resetZoom(editor.getViewportScreenCenter(), anim)}>{Math.round(z * 100)}%</button>
      <button className="vgt-b sm" title="Приблизить" onClick={() => editor.zoomIn(editor.getViewportScreenCenter(), anim)}><Icon name="plus" /></button>
    </div>
  )
}
