import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { DefaultContextMenu, DefaultContextMenuContent, DefaultDashStyle, DefaultFontStyle, DefaultStylePanel, Tldraw, TldrawUiMenuGroup,
  TldrawUiMenuItem, TldrawUiMenuSubmenu, getSnapshot, toRichText, createShapeId, useEditor, useValue } from "tldraw"
import { getAssetUrls } from "@tldraw/assets/selfHosted"
import { VgMediaUtil, Viewer, boardRef, missingAtom, viewerAtom } from "./MediaShape.jsx"
import { MiroBackground } from "./Background.jsx"
import { Toolbar } from "./Toolbar.jsx"
import { TopBar, ZoomBar } from "./TopBar.jsx"
import { AiBar } from "./AiBar.jsx"
import { api, toast, upload } from "./api.js"
import { dropPoint, placeMedia } from "./actions.js"
import { BOARD_THEME, themeAtom } from "./theme.js"

const ASSETS = getAssetUrls({ baseUrl: "/static/board/assets" })
const SHAPES = [VgMediaUtil]
const THEMES = { default: BOARD_THEME }
const DRAWING = new Set(["note", "text", "geo", "arrow", "line", "draw", "highlight", "frame"])

/* Miro shows styles only for what you work with: hidden while nothing is selected and no drawing tool is on. */
function StylePanel(props) {
  const editor = useEditor()
  const show = useValue("vg-sp", () => {
    if (viewerAtom.get()) return false                        // the big player is open: nothing over it
    const sel = editor.getSelectedShapes()
    if (sel.length && sel.every(s => s.type === "vgmedia")) return false   // photos / videos have nothing to style
    return sel.length > 0 || DRAWING.has(editor.getCurrentToolId())
  }, [editor])
  return show ? <DefaultStylePanel {...props} /> : null
}

/* right-click on a video: save it as MP4 / MOV / GIF (tldraw's own export only knows pictures) */
function ContextMenu(props) {
  const editor = useEditor()
  const vid = useValue("vg-cm-vid", () => {
    const s = editor.getOnlySelectedShape()
    return s?.type === "vgmedia" && s.props.kind === "video" ? s.props.path : ""
  }, [editor])
  const save = async (fmt) => {
    toast(fmt === "gif" ? "Делаю GIF…" : "Сохраняю…")
    const r = await api(`/api/board/${boardRef.id}/export-media`, { path: vid, fmt })
    toast(r.ok ? "Готово — показал в Finder" : (r.error || "Не получилось"))
  }
  return (
    <DefaultContextMenu {...props}>
      {vid && (
        <TldrawUiMenuGroup id="vg-video">
          <TldrawUiMenuSubmenu id="vg-video-save" label="Сохранить видео как">
            <TldrawUiMenuGroup id="vg-video-fmt">
              <TldrawUiMenuItem id="vg-mp4" label="MP4" onSelect={() => save("mp4")} />
              <TldrawUiMenuItem id="vg-mov" label="MOV" onSelect={() => save("mov")} />
              <TldrawUiMenuItem id="vg-gif" label="GIF" onSelect={() => save("gif")} />
            </TldrawUiMenuGroup>
          </TldrawUiMenuSubmenu>
        </TldrawUiMenuGroup>
      )}
      <DefaultContextMenuContent />
    </DefaultContextMenu>
  )
}
export function App({ bridge }) {
  const [boards, setBoards] = useState(null)
  const [cur, setCur] = useState(null)          // {id, name, snapshot}
  const [err, setErr] = useState("")
  const open = useCallback(async (id) => {
    bridge.board.onHide?.()                       // flush the board being left
    const r = await api(`/api/board/${id}`)
    if (!r.ok) return setErr(r.error || "Доска не открылась")
    setCur({ id, name: r.meta?.name || "Доска", snapshot: r.snapshot || undefined })
  }, [bridge])
  const onNew = useCallback(async () => {
    const r = await api("/api/board/new", { name: "Новая доска" })
    if (r.ok) { setBoards(r.boards); open(r.board.id) }
  }, [open])
  useEffect(() => {
    api("/api/board/list").then(r => { setBoards(r.boards); open(r.last) }).catch(e => setErr(String(e)))
  }, [open])
  bridge.app.open = async (id) => { const r = await api("/api/board/list"); setBoards(r.boards); open(id) }
  bridge.app.newBoard = onNew
  bridge.app.current = cur?.id
  if (err) return <div className="vgb-err">{err}</div>
  if (!cur || !boards) return <div className="vgb-err">Открываю доску…</div>
  const board = { ...cur, name: boards.find(b => b.id === cur.id)?.name || cur.name }
  return (
    <Board key={cur.id} board={board} boards={boards} bridge={bridge} onOpen={open} onNew={onNew}
      onRenamed={setBoards} onDeleted={(bs) => { setBoards(bs); open(bs[0].id) }} />
  )
}

function Board({ board, boards, bridge, onOpen, onNew, onRenamed, onDeleted }) {
  boardRef.id = board.id
  const [ai, setAi] = useState(false)
  const edRef = useRef(null)
  const saveT = useRef(0)
  const lastDrag = useRef(null)
  const th = useValue("vgb-theme", () => themeAtom.get(), [])
  useEffect(() => {
    const h = (e) => { lastDrag.current = { x: e.clientX, y: e.clientY, t: Date.now() } }
    window.addEventListener("dragover", h, true)
    return () => window.removeEventListener("dragover", h, true)
  }, [])

  const save = useCallback(() => {
    const ed = edRef.current
    if (!ed) return
    clearTimeout(saveT.current)
    saveT.current = 0
    api(`/api/board/${board.id}/save`, { snapshot: getSnapshot(ed.store) }).catch(() => toast("Доска не сохранилась"))
  }, [board.id])
  const saveSoon = useCallback(() => {
    clearTimeout(saveT.current)
    saveT.current = setTimeout(save, 700)
  }, [save])

  const refreshMissing = useCallback(async () => {
    const ed = edRef.current
    if (!ed) return
    const paths = [...new Set(ed.getCurrentPageShapes().filter(s => s.type === "vgmedia").map(s => s.props.path))]
    if (!paths.length) { missingAtom.set({}); return }
    const r = await api("/api/board/stat", { paths }).catch(() => null)
    if (r?.ok) missingAtom.set(r.missing || {})
  }, [])
  const linkPaths = useCallback(async (paths, point) => {
    const ed = edRef.current
    if (!ed || !paths?.length) return
    const d = lastDrag.current                          // a Finder drop lands where the mouse let go
    if (!point && d && Date.now() - d.t < 4000) point = ed.screenToPage({ x: d.x, y: d.y })
    const at = dropPoint(ed, point)
    const r = await api(`/api/board/${board.id}/link`, { paths })
    if (!r.ok || !r.items?.length) return toast(r.error || "Эти файлы не добавились")
    placeMedia(ed, r.items, at)
    refreshMissing()
  }, [board.id, refreshMissing])
  const uploadFiles = useCallback(async (files, point) => {
    const ed = edRef.current
    if (!ed || !files?.length) return
    const at = dropPoint(ed, point)
    const r = await upload(board.id, files)
    if (!r.ok) return toast(r.error || "Не получилось")
    placeMedia(ed, r.items, at)
  }, [board.id])

  useEffect(() => {                                   // VG talks to the board: Finder drops, «Фото, видео»…
    Object.assign(bridge.board, {
      addPaths: (paths) => linkPaths(paths),
      onShow: () => { edRef.current?.focus(); refreshMissing() },
      onHide: () => { if (saveT.current) save(); edRef.current?.blur() },
    })
    const t = setInterval(refreshMissing, 6000)
    const flush = () => { if (saveT.current) save() }
    window.addEventListener("beforeunload", flush)
    return () => { clearInterval(t); window.removeEventListener("beforeunload", flush); flush() }
  }, [bridge, linkPaths, refreshMissing, save])

  const onMedia = async () => {
    const a = window.pywebview?.api
    if (a?.pick_any) {
      const paths = await a.pick_any()
      if (paths?.length) linkPaths(paths)
      return
    }
    const inp = document.createElement("input")
    inp.type = "file"; inp.multiple = true
    inp.onchange = () => uploadFiles([...inp.files])
    inp.click()
  }

  const components = useMemo(() => ({
    Background: MiroBackground, StylePanel, ContextMenu,
    Toolbar: null, MainMenu: null, PageMenu: null, HelpMenu: null, ActionsMenu: null, QuickActions: null,
    DebugPanel: null, DebugMenu: null, MenuPanel: null, TopPanel: null, SharePanel: null, NavigationPanel: null,
    Minimap: null, ZoomMenu: null, KeyboardShortcutsDialog: null,
    InFrontOfTheCanvas: () => (
      <>
        <Toolbar aiOpen={ai} onAi={() => setAi(a => !a)} onMedia={onMedia} />
        <TopBar board={board} boards={boards} onOpen={onOpen} onNew={onNew} onRenamed={onRenamed} onDeleted={onDeleted} />
        <ZoomBar />
        {ai && <AiBar boardId={board.id} onClose={() => setAi(false)} />}
        <Viewer />
      </>
    ),
  }), [board, boards, ai])               // eslint-disable-line react-hooks/exhaustive-deps

  /* a drop from the browser / Telegram pane (not Finder files): the picture itself, not the page it links to */
  const dropRef = useRef(null)
  dropRef.current = (point, e) => {
    const dt = e.dataTransfer
    if (!dt || dt.files?.length) return false                 // files → the normal path (upload / native links)
    const html = dt.getData("text/html") || ""
    const m = html.match(/<img[^>]+src=["']([^"']+)["']/i)
    const link = dt.getData("url") || (dt.getData("text/uri-list") || "").split(/\r?\n/).find(l => l && !l.startsWith("#")) || ""
    const src = m ? m[1].replace(/&amp;/g, "&") : ""
    const cand = src || link
    if (!cand) return false
    dropUrl(cand, link, point)
    return true
  }
  const dropUrl = async (u, link, point) => {
    const ed = edRef.current
    if (!ed) return
    const at = dropPoint(ed, point)
    let r = null
    if (u.startsWith("blob:")) {                                // Telegram: read the picture inside its pane
      toast("Беру картинку…")
      const b = await window.pywebview?.api?.pane_blob(u)
      if (b?.ok) r = await api(`/api/board/${board.id}/import`, { path: b.path }).catch(() => null)
      if (!r?.ok) return toast("Эту картинку не получилось взять — сохрани её и перетащи файлом")
    } else if (/^(https?:|data:)/i.test(u)) {
      r = await api(`/api/board/${board.id}/fetch`, { url: u }).catch(() => null)
      if (!r?.ok && src_is_not(u, link)) r = await api(`/api/board/${board.id}/fetch`, { url: link }).catch(() => null)
    }
    if (r?.ok && r.items?.length) { placeMedia(ed, r.items, at); return }
    const l = /^https?:/i.test(link) ? link : (/^https?:/i.test(u) ? u : "")
    if (l) ed.createShape({ id: createShapeId(), type: "text", parentId: ed.getCurrentPageId(), x: at.x, y: at.y, props: { richText: toRichText(l) } })
    else toast(r?.error || "Не получилось добавить")
  }
  const src_is_not = (a, b) => !!b && a !== b && /^https?:/i.test(b)
  const options = useMemo(() => ({ maxPages: 1, experimental__onDropOnCanvas: ({ point, event }) => dropRef.current?.(point, event) || false }), [])

  const onMount = (editor) => {
    edRef.current = editor
    // isWrapMode: a selection frame takes only what it fully covers (Miro); hold Cmd/Ctrl to take everything it touches
    editor.user.updateUserPreferences({ locale: "ru", colorScheme: themeAtom.get().scheme, isWrapMode: true })
    editor.store.listen(saveSoon, { scope: "document", source: "user" })
    if (localStorage.getItem("vg.board.styled") !== "2") {     // Miro's look by default: clean font, solid lines
      editor.setStyleForNextShapes(DefaultFontStyle, "sans")
      editor.setStyleForNextShapes(DefaultDashStyle, "solid")
      localStorage.setItem("vg.board.styled", "2")
    }

    // Files with a path on disk come from VG's native drop (linked, never copied). The browser's own drop/paste
    // brings File objects without a path: wait a moment — if VG's native drop fired, skip; else upload a copy.
    editor.registerExternalContentHandler("files", async ({ files, point }) => {
      const t0 = Date.now()
      if (window.pywebview) {
        await new Promise(r => setTimeout(r, 450))
        if ((window.VG?.nativeDropAt || 0) >= t0 - 1500) return
      }
      uploadFiles(files, point)
    })
    editor.registerExternalContentHandler("url", async ({ url, point }) => {   // a link: plain text for now (no fetch)
      const at = dropPoint(editor, point)
      editor.createShape({ id: createShapeId(), type: "text", parentId: editor.getCurrentPageId(), x: at.x, y: at.y, props: { richText: toRichText(url) } })
    })
    refreshMissing()
    if (!editor.getCurrentPageShapes().length) editor.setCamera({ x: 0, y: 0, z: 1 })
  }

  return (
    <div className={"vgb th-" + th.key}>
      <Tldraw shapeUtils={SHAPES} components={components} assetUrls={ASSETS} snapshot={board.snapshot} themes={THEMES}
        onMount={onMount} options={options} />
    </div>
  )
}
