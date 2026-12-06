"use strict";
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const S = { chats: [], cur: null, depth: localStorage.getItem("qc.depth") || "normal", busy: false, ctrl: null, files: [],
            model: { state: "idle" }, micOn: false, micBusy: false, micOK: true, since: 0, shown: "" };
const EMPTY = $("#empty").outerHTML;
const DEPTH_HINT = { none: "Отвечает сразу, без раздумий", normal: "Немного думает перед ответом", deep: "Думает долго — для сложных задач" };

async function api(path, body, method) {
  const r = await fetch(path, { method: method || (body === undefined ? "GET" : "POST"), headers: { "Content-Type": "application/json" },
                                body: body === undefined ? undefined : JSON.stringify(body) });
  return r.json();
}
function toast(t, ms = 3200) { const el = $("#toast"); el.textContent = t; el.hidden = false; clearTimeout(toast.t); toast.t = setTimeout(() => (el.hidden = true), ms); }
const copyText = (t) => { if (window.pywebview?.api?.copy) return window.pywebview.api.copy(t); return navigator.clipboard?.writeText(t); };
function modal(title, text, buttons) {
  return new Promise((res) => {
    $("#mtitle").textContent = title; $("#mtext").textContent = text; const box = $("#mbtns"); box.innerHTML = "";
    for (const b of buttons) { const el = document.createElement("button"); el.textContent = b.label; if (b.pri) el.className = "pri";
      el.onclick = () => { $("#modal").hidden = true; res(b.value); }; box.append(el); }
    $("#modal").hidden = false;
  });
}

/* ------------------------------------------------------------------ model state */
function paintModel() {
  const m = S.model, dot = $("#pill .dot"), sd = $("#sdot");
  const cls = m.state === "ready" ? "ready" : m.state === "loading" ? "loading" : (m.state === "refused" || m.state === "error") ? "bad" : "";
  dot.className = "dot " + cls; sd.className = "dot " + cls;
  const txt = { ready: "Qwen3.6-27B · готова", loading: "Загружаю модель…", idle: "Модель не загружена", refused: "Модель не запущена", error: "Ошибка модели" }[m.state] || "…";
  $("#ptext").textContent = txt; $("#sstat").textContent = m.state === "ready" ? "Qwen3.6-27B · локально" : txt;
  const b = $("#banner");
  if (m.state === "loading") { b.hidden = false; b.className = "banner"; b.innerHTML = `<span class="spin"></span><span>Загружаю Qwen3.6-27B в память… обычно 1–3 минуты. Можно уже писать — отправится, когда модель будет готова.</span>`; }
  else if (m.state === "idle" && m.message) { b.hidden = false; b.className = "banner"; b.textContent = m.message; }
  else if (m.state === "refused" || m.state === "error") { b.hidden = false; b.className = "banner bad"; b.textContent = m.message || "Модель не запущена"; }
  else b.hidden = true;
}
async function refreshState() {
  try {
    const d = await api("/api/state"); S.model = d.model; S.micOK = d.mic; paintModel();
    if ((S.model.state === "refused") && !S.asking) { S.asking = true; await askRefusal(); S.asking = false; }
  } catch { /* server restarting */ }
}
async function askRefusal() {
  const m = S.model, key = m.kind + m.message;
  if (S.shown === key) return "dup"; S.shown = key;
  if (m.can_force) {
    const v = await modal("Не хватает памяти", m.message, [{ label: "Отмена", value: "no" }, { label: "Всё равно запустить", value: "force", pri: true }]);
    if (v === "force") { S.shown = ""; await api("/api/model/start", { force: true }); await refreshState(); }
    return v;
  }
  await modal(m.kind === "render" ? "Сейчас идёт рендер" : "Модель не запустилась", m.message, [{ label: "OK", value: "ok", pri: true }]);
  return "ok";
}
async function ensureModel() {
  let st = (await api("/api/state")).model;
  if (st.state === "ready") return true;
  if (st.state !== "loading") { S.shown = ""; st = (await api("/api/model/start", {})).model; }
  const t0 = Date.now();
  while (Date.now() - t0 < 9 * 60 * 1000) {
    await new Promise(r => setTimeout(r, 700));
    S.model = (await api("/api/state")).model; paintModel();
    if (S.model.state === "ready") return true;
    if (S.model.state === "refused" || S.model.state === "error") {
      if (S.model.state === "error") { toast(S.model.message, 6000); return false; }
      S.asking = true; S.shown = ""; const v = await askRefusal(); S.asking = false;
      if (v === "force") continue;
      return false;
    }
  }
  return false;
}

/* ------------------------------------------------------------------ chats list */
const fmtGroup = (t) => { const d = (Date.now() / 1000 - t) / 86400; return d < 1 ? "Сегодня" : d < 2 ? "Вчера" : d < 8 ? "На этой неделе" : "Раньше"; };
function paintList() {
  const box = $("#list"); box.innerHTML = ""; let g = "";
  for (const c of S.chats) {
    const gg = fmtGroup(c.updated); if (gg !== g) { g = gg; const h = document.createElement("div"); h.className = "grp"; h.textContent = g; box.append(h); }
    const el = document.createElement("div"); el.className = "item" + (S.cur && S.cur.id === c.id ? " on" : "");
    el.innerHTML = `<span class="t">${esc(c.title)}</span><button class="x" title="Удалить чат">✕</button>`;
    el.onclick = () => openChat(c.id);
    const x = el.querySelector(".x");
    x.onclick = async (e) => { e.stopPropagation();
      if (!x.classList.contains("ask")) { x.classList.add("ask"); x.textContent = "Удалить?"; setTimeout(() => { x.classList.remove("ask"); x.textContent = "✕"; }, 2500); return; }
      await api("/api/chats/" + c.id, undefined, "DELETE"); if (S.cur && S.cur.id === c.id) newChat(); loadChats(); };
    box.append(el);
  }
}
async function loadChats() { S.chats = (await api("/api/chats")).chats; paintList(); }
async function openChat(id) {
  if (S.busy) return; const d = await api("/api/chats/" + id); if (!d.chat) return;
  S.cur = d.chat; setDepth(S.cur.depth || S.depth, false); $("#title").textContent = S.cur.title; renderAll(); paintList();
}
function newChat() { if (S.busy) return; S.cur = null; S.files = []; paintFiles(); $("#title").textContent = "Новый чат"; renderAll(); paintList(); $("#in").focus(); }

/* ------------------------------------------------------------------ messages */
function chipsHTML(atts) {
  return (atts || []).map(a => `<div class="chip${a.truncated ? " warn" : ""}" title="${esc(a.note || "")}">${a.kind === "image" ? "🖼" : a.kind === "pdf" ? "📕" : "📄"}<span class="n">${esc(a.name)}</span>${a.truncated ? "<em>обрезан</em>" : ""}</div>`).join("");
}
function mkUser(m) {
  const el = document.createElement("div"); el.className = "msg user";
  el.innerHTML = (m.attachments?.length ? `<div class="chips">${chipsHTML(m.attachments)}</div>` : "") + (m.content ? `<div class="bubble">${esc(m.content)}</div>` : "");
  return el;
}
function mkAI(m) {
  const el = document.createElement("div"); el.className = "msg ai";
  el.innerHTML = `<div class="thinkwrap"></div><div class="note" hidden></div><div class="body"></div><div class="acts"></div>`;
  fillAI(el, m, false); return el;
}
function fillAI(el, m, live) {
  const tw = el.querySelector(".thinkwrap");
  if (m.reasoning) {
    let d = tw.querySelector("details");
    if (!d) { d = document.createElement("details"); d.className = "think"; d.innerHTML = `<summary><span class="lbl"></span></summary><div class="tx"></div>`; tw.append(d); }
    d.classList.toggle("live", !!m.thinking);
    d.querySelector(".lbl").textContent = m.thinking ? "Думаю…" : `Раздумья${m.think_s ? " · " + Math.round(m.think_s) + " с" : ""}`;
    d.querySelector(".tx").textContent = m.reasoning;
    const tx = d.querySelector(".tx"); if (m.thinking && d.open) tx.scrollTop = tx.scrollHeight;
  } else tw.innerHTML = "";
  const n = el.querySelector(".note"); if (m.noteText) { n.hidden = false; n.textContent = m.noteText; } else n.hidden = true;
  const body = el.querySelector(".body");
  if (m.error) body.innerHTML = `<div class="err">${esc(m.error)}</div>`;
  else { body.innerHTML = VG.md(m.content || ""); body.classList.toggle("cursor", live && !m.thinking); }
}
function actsHTML(el, m, last) {
  const a = el.querySelector(".acts"); a.innerHTML = "";
  const cp = document.createElement("button"); cp.textContent = "Копировать"; cp.onclick = () => { copyText(m.content || ""); cp.textContent = "Скопировано"; setTimeout(() => (cp.textContent = "Копировать"), 1300); };
  a.append(cp);
  if (last) { const rg = document.createElement("button"); rg.textContent = "Повторить"; rg.onclick = () => send(true); a.append(rg); }
  el.classList.toggle("last", !!last);
}
function renderAll() {
  const box = $("#msgs"); box.innerHTML = "";
  if (!S.cur || !S.cur.messages.length) { box.innerHTML = EMPTY; return; }
  const ms = S.cur.messages;
  ms.forEach((m, i) => { if (m.role === "user") box.append(mkUser(m)); else { const el = mkAI(m); actsHTML(el, m, i === ms.length - 1); box.append(el); } });
  box.scrollTop = box.scrollHeight;
}
const atBottom = () => { const b = $("#msgs"); return b.scrollHeight - b.scrollTop - b.clientHeight < 90; };

/* ------------------------------------------------------------------ send / stream */
function paintSend() {
  const b = $("#send"), empty = !$("#in").value.trim() && !S.files.length;
  b.className = "send" + (S.busy ? " stop" : empty ? " off" : "");
  b.innerHTML = S.busy ? `<svg viewBox="0 0 24 24"><rect x="5" y="5" width="14" height="14" rx="2.5"/></svg>` : `<svg viewBox="0 0 24 24"><path d="M12 19V5M5 12l7-7 7 7"/></svg>`;
  b.title = S.busy ? "Остановить (Esc)" : "Отправить (Enter)";
}
async function send(regen = false) {
  if (S.busy) return;
  const inp = $("#in"); const text = regen ? "" : inp.value.trim();
  if (!regen && !text && !S.files.length) return;
  S.busy = true; paintSend();
  try {
    if (!(await ensureModel())) { return; }
    if (!S.cur) { S.cur = (await api("/api/chats", {})).chat; }
    const ids = S.files.map(f => f.id), atts = S.files.slice();
    const box = $("#msgs"); box.querySelector("#empty")?.remove();
    if (regen) { const last = box.querySelector(".msg.ai:last-child"); last?.remove(); while (S.cur.messages.length && S.cur.messages[S.cur.messages.length - 1].role === "assistant") S.cur.messages.pop(); }
    else { const um = { role: "user", content: text, attachments: atts }; S.cur.messages.push(um); box.append(mkUser(um)); inp.value = ""; autosize(); S.files = []; paintFiles(); }
    box.querySelectorAll(".msg.ai").forEach(a => { a.classList.remove("last"); a.querySelector(".acts").innerHTML = ""; });
    const m = { role: "assistant", content: "", reasoning: "", thinking: S.depth !== "none", noteText: "" };
    const el = mkAI(m); box.append(el); box.scrollTop = box.scrollHeight; fillAI(el, m, true);
    S.ctrl = new AbortController(); let done = false, raf = 0;
    const paint = () => { raf = 0; const stick = atBottom(); fillAI(el, m, true); if (stick) box.scrollTop = box.scrollHeight; };
    try {
      const r = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, signal: S.ctrl.signal,
        body: JSON.stringify({ chat_id: S.cur.id, text, depth: S.depth, attachments: ids, regenerate: regen }) });
      if (!r.ok || !r.body) { const e = await r.json().catch(() => ({})); m.error = e.error || "Ошибка сервера"; paint(); return; }
      const rd = r.body.getReader(), dec = new TextDecoder(); let buf = "";
      for (;;) {
        const { value, done: fin } = await rd.read(); if (fin) break;
        buf += dec.decode(value, { stream: true }); let i;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          const line = buf.slice(0, i).trim(); buf = buf.slice(i + 2); if (!line.startsWith("data:")) continue;
          const ev = JSON.parse(line.slice(5));
          if (ev.t === "start") { if (ev.title) { S.cur.title = ev.title; $("#title").textContent = ev.title; } }
          else if (ev.t === "reasoning") { m.reasoning += ev.d; m.thinking = true; }
          else if (ev.t === "content") { m.content += ev.d; m.thinking = false; }
          else if (ev.t === "note") { m.noteText = ev.d; }
          else if (ev.t === "error") { m.error = ev.d; m.thinking = false; }
          else if (ev.t === "done") { m.think_s = ev.think_s; m.thinking = false; if (ev.note) m.noteText = ev.note; done = true; }
          if (!raf) raf = requestAnimationFrame(paint);
        }
      }
    } catch (e) { if (e.name !== "AbortError") m.error = "Связь с приложением потеряна: " + e.message; }
    if (raf) cancelAnimationFrame(raf);
    m.thinking = false; { const stick = atBottom(); fillAI(el, m, false); if (stick) box.scrollTop = box.scrollHeight; }
    if (!m.error || m.content) { S.cur.messages.push({ role: "assistant", content: m.content, reasoning: m.reasoning, think_s: m.think_s }); }
    actsHTML(el, m, true); { const stick = atBottom(); if (stick) box.scrollTop = box.scrollHeight; } await loadChats();
  } finally { S.busy = false; S.ctrl = null; paintSend(); }
}
const stop = () => { S.ctrl?.abort(); };

/* ------------------------------------------------------------------ files */
const fmtSize = (a) => a.kind === "image" ? "" : a.chars ? (a.chars > 1000 ? Math.round(a.chars / 1000) + "K симв." : a.chars + " симв.") : "";
function paintFiles() {
  const box = $("#files"); box.innerHTML = "";
  for (const f of S.files) {
    const el = document.createElement("div"); el.className = "chip" + (f.truncated || f.note ? " warn" : ""); el.title = f.note || f.name;
    el.innerHTML = (f.kind === "image" ? `<img src="/api/attach/${f.id}/raw">` : f.kind === "pdf" ? "📕" : "📄") + `<span class="n">${esc(f.name)}</span><em>${fmtSize(f)}</em><button class="rm" title="Убрать">✕</button>`;
    el.querySelector(".rm").onclick = () => { S.files = S.files.filter(x => x !== f); paintFiles(); paintSend(); };
    box.append(el);
  }
  paintSend();
}
function gotFiles(d) {
  for (const f of d.files || []) { S.files.push(f); if (f.note && f.kind !== "image") toast(f.name + ": " + f.note, 4500); }
  for (const e of d.errors || []) toast(e, 4500);
  paintFiles();
}
async function attachPaths(paths) { gotFiles(await api("/api/attach_path", { paths })); }
async function upload(files) {
  const fd = new FormData(); for (const f of files) fd.append("files", f);
  const r = await fetch("/api/attach", { method: "POST", body: fd }); gotFiles(await r.json());
}
window.onNativeDrop = (paths) => { $("#drop").hidden = true; attachPaths(paths); };
let dragDepth = 0;
addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; $("#drop").hidden = false; });
addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; $("#drop").hidden = true; } });
addEventListener("dragover", (e) => e.preventDefault());
addEventListener("drop", (e) => { e.preventDefault(); dragDepth = 0; $("#drop").hidden = true;
  if (window.pywebview) return;               /* the app delivers real paths through onNativeDrop */
  if (e.dataTransfer?.files?.length) upload([...e.dataTransfer.files]); });
$("#attach").onclick = async () => {
  if (window.pywebview?.api?.pick_files) { const p = await window.pywebview.api.pick_files(); if (p?.length) attachPaths(p); }
  else $("#file").click();
};
$("#file").onchange = (e) => { if (e.target.files.length) upload([...e.target.files]); e.target.value = ""; };

/* ------------------------------------------------------------------ voice */
function paintMic() { const b = $("#mic"); b.className = "ico" + (S.micOn ? " rec" : S.micBusy ? " busy" : ""); b.title = S.micOn ? "Остановить запись" : S.micBusy ? "Расшифровываю…" : "Надиктовать голосом"; }
$("#mic").onclick = async () => {
  if (S.micBusy) return;
  if (!S.micOn) {
    const r = await api("/api/mic/start", {}); if (!r.ok) { toast(r.error || "Микрофон недоступен", 5000); return; }
    S.micOn = true; paintMic(); $("#in").placeholder = "Говори… нажми микрофон ещё раз, когда закончишь";
  } else {
    S.micOn = false; S.micBusy = true; paintMic(); $("#in").placeholder = "Расшифровываю речь (GigaAM)…";
    let r; try { r = await api("/api/mic/stop", {}); } catch { r = { ok: false, error: "нет связи с приложением" }; }
    S.micBusy = false; paintMic(); $("#in").placeholder = "Напиши сообщение…";
    if (!r.ok) { toast(r.error || "Не получилось расшифровать", 5000); return; }
    if (!r.text) { toast("Речь не распознана"); return; }
    const t = $("#in"); t.value = (t.value ? t.value.replace(/\s*$/, " ") : "") + r.text; autosize(); paintSend(); t.focus();
  }
};

/* ------------------------------------------------------------------ input / depth */
function autosize() { const t = $("#in"); t.style.height = "auto"; t.style.height = Math.min(200, t.scrollHeight) + "px"; }
function setDepth(d, save = true) {
  S.depth = d; if (save) localStorage.setItem("qc.depth", d);
  document.querySelectorAll("#depth button").forEach(b => b.classList.toggle("on", b.dataset.d === d)); $("#hint").textContent = DEPTH_HINT[d];
}
document.querySelectorAll("#depth button").forEach(b => (b.onclick = () => setDepth(b.dataset.d)));
$("#in").addEventListener("input", () => { autosize(); paintSend(); });
$("#in").addEventListener("keydown", async (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (S.busy) return; send(); }
  else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "v" && window.pywebview?.api?.paste_any) {
    e.preventDefault(); let r = {}; try { r = await window.pywebview.api.paste_any(); } catch { /* ignore */ }
    if (r.files?.length) attachPaths(r.files);
    else if (r.text) { const t = e.target, a = t.selectionStart, b = t.selectionEnd; t.value = t.value.slice(0, a) + r.text + t.value.slice(b); t.selectionStart = t.selectionEnd = a + r.text.length; autosize(); paintSend(); }
  }
});
$("#in").addEventListener("paste", (e) => { const fs = [...(e.clipboardData?.files || [])]; if (fs.length && !window.pywebview) { e.preventDefault(); upload(fs); } });
$("#send").onclick = () => (S.busy ? stop() : send());
$("#new").onclick = newChat;
$("#toggle").onclick = () => $("#side").classList.toggle("off");
addEventListener("keydown", (e) => {
  if (e.key === "Escape" && S.busy) stop();
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "n") { e.preventDefault(); newChat(); }
});

/* ------------------------------------------------------------------ boot */
(async function boot() {
  setDepth(S.depth, false); paintSend(); autosize();
  await refreshState(); await loadChats();
  if (S.chats.length && !new URLSearchParams(location.search).has("new")) { /* a fresh window starts on a new chat; history is in the list */ }
  renderAll();
  setInterval(refreshState, 2000);
  $("#in").focus();
})();
