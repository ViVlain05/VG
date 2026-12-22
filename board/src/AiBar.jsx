import { useEffect, useRef, useState } from "react"
import { renderPlaintextFromRichText, useEditor } from "tldraw"
import { Icon } from "./icons.jsx"
import { api } from "./api.js"
import { addStickies, boardText } from "./actions.js"

/* ✦ — the chat at the bottom, one line like Miro's «С чего начнём?»: [нейросеть · модель · уровень ▾] [текст] [🎤] [↑].
   Any AI connected in VG (Claude, GPT, Grok, the local one). Selected things on the board go along as context;
   a ```board block in the answer becomes stickers on the board. The field grows up to 3 lines, then scrolls. */
const PREF = "vg.board.ai"
const BLOCK = /```board\s*([\s\S]*?)```/
const LINE = 21, MAX_LINES = 3

function ModelPick({ engines, eng, model, effort, onPick }) {
  const [open, setOpen] = useState(false)
  const ref = useRef(null)
  useEffect(() => {
    if (!open) return
    const h = (e) => { if (!ref.current?.contains(e.target)) setOpen(false) }
    window.addEventListener("pointerdown", h, true)
    return () => window.removeEventListener("pointerdown", h, true)
  }, [open])
  if (!eng) return null
  const ml = eng.models.find(m => m.key === model)?.label
  const el = eng.efforts.find(x => x.key === effort)?.label
  const Row = ({ on, label, note, click }) => (
    <button className={"vgf-row" + (on ? " cur" : "")} onClick={click}>
      <b>{label}</b>{note && <small>{note}</small>}{on && <Icon name="check" size={15} />}
    </button>
  )
  return (
    <div className="vgai-pick" ref={ref}>
      <button className={"vgai-chip" + (open ? " on" : "")} title={[eng.name, eng.models.length > 1 ? ml : "", el].filter(Boolean).join(" · ")} onClick={() => setOpen(o => !o)}>
        <span>{eng.name}</span><Icon name="down" size={14} />
      </button>
      {open && (
        <div className="vgai-menu">
          <div className="vgf-h">Нейросеть</div>
          {engines.map(e => <Row key={e.key} on={e.key === eng.key} label={e.name} click={() => onPick({ engine: e.key })} />)}
          {eng.models.length > 1 && <><i className="vgf-sep" /><div className="vgf-h">Модель</div>
            {eng.models.map(m => <Row key={m.key} on={m.key === model} label={m.label} note={m.note} click={() => onPick({ [eng.key + ":model"]: m.key })} />)}</>}
          {eng.efforts.length > 0 && <><i className="vgf-sep" /><div className="vgf-h">Уровень</div>
            <div className="vgai-levels">
              {eng.efforts.map(x => (
                <button key={x.key} className={"vgai-lv" + (x.key === effort ? " on" : "")} onClick={() => onPick({ [eng.key + ":effort"]: x.key })}>{x.label}</button>
              ))}
            </div></>}
          {engines.length < 4 && <div className="vgf-hint">GPT и Grok появятся здесь, когда подключишь их во вкладке CC</div>}
        </div>
      )}
    </div>
  )
}

/* How high this font's letters sit in their line, in em: «TT Commons» has a tall ascent and looks lifted next to icons, the
   system font doesn't. Texts of the bar go down by it (board.css --n). The same in app/static/figma/ui.html. */
let nudge = null
function textNudge() {
  if (nudge) return nudge
  const f = getComputedStyle(document.querySelector(".vgb") || document.body).fontFamily
  const c = document.createElement("canvas").getContext("2d")
  c.font = "550 100px " + f
  const d = document.createElement("div"), i = document.createElement("i")
  d.style.cssText = `position:absolute;visibility:hidden;font:550 100px/200px ${f}`
  i.style.cssText = "display:inline-block;width:1px;height:0"
  d.append("H", i)
  document.body.append(d)
  const a = d.getBoundingClientRect(), k = a.height / 200 || 1             // k: VG's interface scale
  const base = (i.getBoundingClientRect().bottom - a.top) / k
  d.remove()
  const n = (100 - (base - c.measureText("H").actualBoundingBoxAscent / 2)) / 100
  return (nudge = Math.max(-0.15, Math.min(0.2, n || 0)).toFixed(3) + "em")
}

export function AiBar({ boardId, onClose }) {
  const editor = useEditor()
  const [engines, setEngines] = useState(null)
  const [sel, setSel] = useState(() => { try { return JSON.parse(localStorage.getItem(PREF) || "{}") } catch { return {} } })
  const [text, setText] = useState("")
  const [msgs, setMsgs] = useState([])
  const [busy, setBusy] = useState("")
  const [chat, setChat] = useState(null)
  const [mic, setMic] = useState("")                 // "" | "rec" | "wait"
  const ta = useRef(null)
  const list = useRef(null)

  useEffect(() => { api("/api/board/ai/models").then(r => setEngines(r.engines || [])).catch(() => setEngines([])) }, [])
  useEffect(() => { ta.current?.focus() }, [])
  useEffect(() => { list.current?.scrollTo({ top: 1e6, behavior: "smooth" }) }, [msgs, busy])
  useEffect(() => { setChat(null); setMsgs([]) }, [boardId])
  useEffect(() => {                                  // 1 line → up to 3, then it scrolls
    const t = ta.current
    if (!t) return
    t.style.height = "auto"
    const h = Math.min(t.scrollHeight, LINE * MAX_LINES + 4)
    t.style.height = h + "px"
    t.style.overflowY = t.scrollHeight > h + 1 ? "auto" : "hidden"
  }, [text])

  const eng = engines?.find(e => e.key === sel.engine) || engines?.[0]
  const model = eng && (eng.models.find(m => m.key === sel[eng.key + ":model"])?.key || eng.model || eng.models[0]?.key)
  const effort = eng?.efforts?.length ? (eng.efforts.find(x => x.key === sel[eng.key + ":effort"])?.key || eng.effort || eng.efforts[0].key) : null
  const save = (patch) => setSel(s => { const n = { ...s, ...patch }; localStorage.setItem(PREF, JSON.stringify(n)); return n })

  const toggleMic = async () => {
    const V = window.VG?.voice
    if (!V) return
    if (mic === "rec") {
      setMic("wait")
      const r = await V.stop()
      setMic("")
      if (r?.ok && r.text) setText(t => (t ? t.trimEnd() + " " : "") + r.text.trim())
      else if (r && !r.ok) window.VG.toast(r.error || "Не расслышал")
      ta.current?.focus()
      return
    }
    const r = await V.start()
    if (r?.ok) setMic("rec")
    else window.VG.toast(r?.error || "Микрофон недоступен")
  }

  const send = async () => {
    const t = text.trim()
    if (!t || busy || !eng) return
    setText("")
    setMsgs(m => [...m, { role: "user", text: t }])
    setBusy("Думает…")
    const context = boardText(editor, renderPlaintextFromRichText)
    const sameChat = chat && chat.engine === eng.key ? chat.id : null
    const r = await api("/api/board/ai/send", { engine: eng.key, model, effort, text: t, context, chat: sameChat }).catch(e => ({ ok: false, error: String(e) }))
    if (!r.ok) { setBusy(""); setMsgs(m => [...m, { role: "err", text: r.error || "Не отправилось" }]); return }
    setChat({ id: r.chat, engine: eng.key })
    const anchor = editor.getSelectionPageBounds()
    for (;;) {
      await new Promise(res => setTimeout(res, 1200))
      const q = await api("/api/board/ai/result?chat=" + encodeURIComponent(r.chat)).catch(() => null)
      if (!q) continue
      if (q.state === "running" || q.state === "waiting") { setBusy(q.why ? q.why : q.state === "waiting" ? "Ждёт…" : "Думает…"); continue }
      setBusy("")
      if (q.state === "error") { setMsgs(m => [...m, { role: "err", text: q.error || "Ошибка" }]); return }
      let answer = q.text || ""
      const mm = answer.match(BLOCK)
      let placed = 0
      if (mm) {
        answer = answer.replace(BLOCK, "").trim()
        try {
          const j = JSON.parse(mm[1])
          const items = (j.items || []).filter(x => x && x.text)
          if (items.length) {
            const near = anchor ? { x: anchor.maxX + 80 + 400, y: anchor.center.y } : null
            addStickies(editor, items, j.title || "", near)
            placed = items.length
          }
        } catch {}
      }
      setMsgs(m => [...m, { role: "ai", text: answer || (placed ? "Готово" : "…"), placed }])
      return
    }
  }

  return (
    <div className="vgai" style={{ "--n": textNudge() }} onPointerDown={e => e.stopPropagation()} onKeyDown={e => e.stopPropagation()}>
      {(msgs.length > 0 || busy) && (
        <div className="vgai-log" ref={list}>
          <button className="vgai-new" title="Новый разговор" onClick={() => { setChat(null); setMsgs([]) }}>Новый чат</button>
          {msgs.map((m, i) => (
            <div key={i} className={"vgai-m " + m.role}>
              {m.text}{m.placed ? <small> · на доске: {m.placed} стикер{m.placed === 1 ? "" : m.placed < 5 ? "а" : "ов"}</small> : null}
            </div>
          ))}
          {busy && <div className="vgai-m ai busy"><i className="vgai-dots"><b /><b /><b /></i>{busy}</div>}
        </div>
      )}
      <div className="vgai-box">
        <ModelPick engines={engines || []} eng={eng} model={model} effort={effort} onPick={save} />
        <textarea ref={ta} rows={1} value={text}
          placeholder={engines && !engines.length ? "Подключи ИИ во вкладке CC" : mic === "rec" ? "Говори…" : "С чего начнём?"}
          onChange={e => setText(e.target.value)}
          onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send() } if (e.key === "Escape") onClose() }} />
        {window.VG?.voice && (
          <button className={"vgai-mic" + (mic ? " " + mic : "")} title={mic === "rec" ? "Остановить и вставить текст" : "Голосом"}
            disabled={mic === "wait"} onClick={toggleMic}><Icon name="mic" size={19} /></button>
        )}
        <button className="vgai-send" disabled={!text.trim() || !!busy || !eng} title="Отправить (Enter)" onClick={send}><Icon name="send" size={18} sw={2.2} /></button>
      </div>
    </div>
  )
}
