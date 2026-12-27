/* CC — Claude Code: projects (folders, nestable) and chats in a persistent side panel; a centred input that glides
   to the bottom after the first message. Claude itself is not wired yet: messages are stored and wait. */
(() => {
const $ = (id) => document.getElementById("cc-" + id);
const api = (p, b) => VG.api("/cc" + p, b);
const { esc, toast } = VG;
const I = {
  folder: '<svg class="fi" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2.2h7a2 2 0 0 1 2 2v7.8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/></svg>',
  tw: '<svg class="tw" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9.5l6 6 6-6"/></svg>',
  plus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 5.5v13M5.5 12h13"/></svg>',
  newc: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h8"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/></svg>',
  pen: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16z"/></svg>',
  del: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>',
  ok: '<svg class="ok" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
  file: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/></svg>',
  spark: '<svg class="spark" viewBox="0 0 24 24" fill="currentColor"><path d="M12 2.5l1.6 6.1 6.1-2.4-4 5.1 5.1 3.3-6.3.4.4 6.5-2.9-5.8-2.9 5.8.4-6.5-6.3-.4 5.1-3.3-4-5.1 6.1 2.4z"/></svg>',
};
/* the list comes from the server (cc.py MODEL_LIST + app/cc_models.py: what Anthropic has now); this is only the first frame */
let MODEL_GROUPS = [], MODELS = {};
function setModels(list) {
  const g = new Map();
  for (const m of list || []) { const f = m.label.split(" ")[0]; if (!g.has(f)) g.set(f, []); g.get(f).push([m.key, m.label, m.note]); }
  MODEL_GROUPS = [...g]; MODELS = Object.fromEntries((list || []).map(m => [m.key, m.label]));
}
setModels([{ key: "claude-sonnet-5-6", label: "Sonnet 5.6", note: "по умолчанию" }, { key: "claude-opus-5-6", label: "Opus 5.6" }]);
/* the same levels as Claude Code (extra = xhigh); Ultra is a separate switch = Ultracode on top of any level (see cc.py) */
const EFFORTS = { low: "low", medium: "medium", high: "high", extra: "extra", max: "max" };
/* engines: Claude Code in Windows, or a local model on the Mac (MLX, gpt-oss) — no VPN, no VM, no limits */
const L_EFFORTS = { low: "low", medium: "medium", high: "high" };
const Q_EFFORTS = {                         // Qwen3.x: low = thinking off; medium/high = thinking on (high: more thorough)
  low: 'low<small>без размышлений — быстрее</small>', medium: 'medium<small>думает перед ответом</small>',
  high: 'high<small>думает тщательнее</small>' };
function localFamily(c) {
  const lm = (c && c.model) || S.settings.local_model || "gpt-oss-20b";
  const info = ((S.local || {}).models || []).find(m => m.key === lm);
  return (info && info.family) || "harmony";
}
const engineOf = (c) => c ? (c.engine || "claude") : ((S.settings || {}).engine || "claude");
const gb = (b) => (b / 1e9).toFixed(1).replace(".", ",") + " ГБ";
I.chev = '<svg class="chv" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M9 5.5l6.5 6.5L9 18.5"/></svg>';
const ACTIVE = (c) => c && !c.archived && (c.status === "running" || c.status === "question") && c.run && c.run.pct != null;
function ring(pct, cls = "") {
  const r = 6, L = 2 * Math.PI * r, v = Math.max(0, Math.min(100, pct || 0));
  return `<svg class="cc-ring ${cls}" viewBox="0 0 16 16" title="${Math.round(v)}%"><circle cx="8" cy="8" r="${r}"/><circle class="f" cx="8" cy="8" r="${r}" stroke-dasharray="${(L * v / 100).toFixed(2)} ${L.toFixed(2)}"/></svg>`;
}

let S = { settings: {}, projects: [], chats: [] };
let cur = null, msgs = [], files = [], rec = null, sending = false, edit = null, ibarUpd = () => {};
const short = (p) => String(p || "").replace(/^\/Users\/[^/]+/, "~");
const base = (p) => String(p || "").split("/").filter(Boolean).pop() || p;
const chatOf = (id) => S.chats.find(c => c.id === id);
const projOf = (id) => S.projects.find(p => p.id === id);

/* ---------- panel ---------- */
function setPanel(open) {
  G().classList.toggle("panel-open", open);
  document.body.classList.toggle("cc-panel-open", open);
}
const G = () => document.getElementById("view-cc");
function togglePanel() { setPanel(!G().classList.contains("panel-open")); }

/* ---------- tree ---------- */
/* CC and LAI keep separate sidebars: chats by their engine; projects tagged with an engine show only there
   (untagged, older projects are shared — the same folder may serve both). */
const engNow = () => engineOf(cur && chatOf(cur));
const projMine = (p) => (p.engine || "claude") === engNow();      // every AI has its own projects; untagged = Claude Code
const chatMine = (c) => (c.engine || "claude") === engNow();
function kidsOf(pid, arch = false) { return S.projects.filter(p => (p.parent || null) === pid && !!p.archived === arch && projMine(p)).sort((a, b) => a.name.localeCompare(b.name, "ru")); }
function isUnder(pid, top) { let x = pid, n = 0; while (x && n++ < 50) { if (x === top) return true; x = projOf(x)?.parent; } return false; }
function chatsIn(pid) { return S.chats.filter(c => (c.project || null) === pid && !c.archived && chatMine(c)); }
const PROJ_SHOW = 5;          // projects visible before «Ещё N» (Dima, 2026-12-06: 5)
const fold = Object.assign({ proj: true, chats: true, allProj: false }, JSON.parse(localStorage.getItem("cc.fold") || "{}"));
function saveFold() { localStorage.setItem("cc.fold", JSON.stringify(fold)); }
function lastAct(p) {         // newest activity in the project or its sub-projects (chat updates), else its creation
  return S.chats.reduce((m, c) => (chatMine(c) && isUnder(c.project, p.id) ? Math.max(m, c.updated || 0) : m), p.created || 0);
}
async function newPlainChat() {
  if (archView) setArchView(false);
  apply(await api("/api/settings", { plain: true }));
  newChat();
}
function renderTree() {
  const box = $("tree");
  const sc = box.scrollTop;
  box.innerHTML = "";
  if (archView) { renderArchive(box); box.scrollTop = sc; return; }
  const walk = (pid, d, into, list) => (list || kidsOf(pid)).forEach(p => {
    const row = document.createElement("div");
    const isCur = !cur && S.settings.project === p.id;
    row.className = "cc-row pr" + (p.open === false ? " closed" : "") + (isCur ? " cur" : "");
    row.style.setProperty("--d", d); row.title = short(p.path) + (p.exists ? "" : " · папки пока нет");
    if (edit?.kind === "rproj" && edit.id === p.id) {
      into.appendChild(editRow(d, "Название проекта", (v) => renameProject(p, v), p.name));
    } else {
      const act = S.chats.filter(c => ACTIVE(c) && chatMine(c) && isUnder(c.project, p.id));
      row.innerHTML = `${I.tw}${I.folder}<span class="nm">${esc(p.name)}</span>` +
        (act.length ? ring(act.reduce((a, c) => a + c.run.pct, 0) / act.length) : "");
      if (act.length) row.title += ` · в работе: ${act.length}`;
      row.onclick = () => { p.open = p.open === false; api(`/api/project/${p.id}/toggle`, { open: p.open }); renderTree(); };
      row.oncontextmenu = (e) => { e.preventDefault(); projMenu(p, row, e); };
    }
    if (!(edit?.kind === "rproj" && edit.id === p.id)) into.appendChild(row);
    const kids = document.createElement("div");
    kids.className = "cc-kids" + (p.open === false ? " closed" : "");
    const inner = document.createElement("div");
    kids.appendChild(inner); into.appendChild(kids);
    if (edit?.kind === "proj" && edit.parent === p.id) inner.appendChild(editRow(d + 1, "Название подпроекта", (v) => addProject(v, p.id)));
    walk(p.id, d + 1, inner);
    const cs = chatsIn(p.id);
    chatTree(cs, d, inner);
    if (!cs.length && !kidsOf(p.id).length && !(edit?.parent === p.id)) {
      const e = document.createElement("div"); e.className = "cc-empty"; e.style.setProperty("--d", d); e.textContent = "пока без чатов"; inner.appendChild(e);
    }
  });
  // ПРОЕКТЫ: up to PROJ_SHOW most recently active top-level projects; the rest behind «Ещё N»
  $("secMain").classList.toggle("closed", !fold.proj);
  if (fold.proj) {
    if (edit?.kind === "proj" && !edit.parent) box.appendChild(editRow(0, "Название проекта", (v) => addProject(v, null)));
    const top = kidsOf(null).sort((a, b) => lastAct(b) - lastAct(a));
    const shown = fold.allProj ? top : top.slice(0, PROJ_SHOW);
    walk(null, 0, box, shown);
    if (top.length > PROJ_SHOW) {
      const m = document.createElement("div");
      m.className = "cc-row more";
      m.innerHTML = `<span class="nm">${fold.allProj ? "Свернуть" : `Ещё ${top.length - PROJ_SHOW}`}</span>${I.tw}`;
      m.classList.toggle("up", fold.allProj);
      m.onclick = () => { fold.allProj = !fold.allProj; saveFold(); renderTree(); };
      box.appendChild(m);
    }
  }
  // ЧАТЫ: plain chats (no project, whole home folder) — right under the last visible project
  const h = document.createElement("div");
  h.className = "cc-sec fold chats" + (fold.chats ? "" : " closed");
  h.innerHTML = `<button class="cc-fold" title="Свернуть / развернуть чаты">${I.tw}<span>Чаты</span></button>
    <button class="cc-ib" data-plain="1" title="Новый чат без проекта (доступ ко всему компьютеру, папка ~)"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M12 5.5v13M5.5 12h13"/></svg></button>`;
  h.querySelector(".cc-fold").onclick = () => { fold.chats = !fold.chats; saveFold(); renderTree(); };
  h.querySelector("[data-plain]").onclick = newPlainChat;
  box.appendChild(h);
  if (fold.chats) {
    const loose = chatsIn(null).sort((a, b) => (b.updated || 0) - (a.updated || 0));
    chatTree(loose, -1, box);
    if (!loose.length) { const e = document.createElement("div"); e.className = "cc-empty"; e.style.paddingLeft = "12px"; e.textContent = "пока без чатов"; box.appendChild(e); }
  }
  box.scrollTop = sc;
  const inp = document.querySelector("#cc-panel input"); if (inp) { inp.focus(); inp.select(); }
}
let archView = false;     // the panel shows the archive instead of the projects (same place, same layout)
function setArchView(on) {
  archView = on; edit = null;
  $("secMain").classList.toggle("hidden", on); $("secArch").classList.toggle("hidden", !on);
  $("tree").scrollTop = 0; renderTree();
}
function renderArchive(box) {
  const projs = S.projects.filter(p => p.archived && projMine(p) && !(p.parent && projOf(p.parent)?.archived));
  const chats = S.chats.filter(c => c.archived && chatMine(c) && !projOf(c.project)?.archived);
  if (!projs.length && !chats.length) { box.innerHTML = '<div class="cc-empty" style="padding-left:12px">Архив пуст</div>'; return; }
  projs.forEach(p => {
    const row = document.createElement("div"); row.className = "cc-row pr"; row.style.paddingLeft = "10px";
    row.innerHTML = `${I.folder}<span class="nm">${esc(p.name)}</span>`; row.title = short(p.path) + " · правый клик — восстановить или удалить";
    row.oncontextmenu = row.onclick = (e) => { e.preventDefault(); archMenu("project", p, row, e); };
    box.appendChild(row);
  });
  chats.forEach(c => {
    const row = document.createElement("div"); row.className = "cc-row ch"; row.style.paddingLeft = "12px";
    row.innerHTML = `<span class="nm">${esc(c.title)}</span>`; row.title = "Правый клик — восстановить или удалить";
    row.oncontextmenu = row.onclick = (e) => { e.preventDefault(); archMenu("chat", c, row, e); };
    box.appendChild(row);
  });
}
/* chats inside a chat (Dima, 2026-12-25), as in the Claude app; one whose outer chat is elsewhere or in the archive stands on its own */
let subOf = null;                                    // «Новый подчат»: the chat being started goes inside this one
const shut = new Set(JSON.parse(localStorage.getItem("cc.shut") || "[]"));
function chatTree(list, d, into) {
  const ids = new Set(list.map(c => c.id)), up = new Map(list.map(c => [c.id, c.parent]));
  const loops = (c) => { let x = c.id, n = 0; while (x && ids.has(x) && n++ < 30) x = up.get(x); return n > 29; };
  const inside = (c) => c.parent && c.parent !== c.id && ids.has(c.parent) && !loops(c);
  const put = (c, k, box) => {
    const row = chatRow(c, k), kids = list.filter(x => inside(x) && x.parent === c.id), fresh = subOf === c.id && !cur;
    box.appendChild(row);
    if (!kids.length && !fresh) return;
    const wrap = document.createElement("div"), inner = document.createElement("div"), closed = shut.has(c.id) && !fresh;
    wrap.className = "cc-kids" + (closed ? " closed" : ""); wrap.appendChild(inner); box.appendChild(wrap);
    if (kids.length && !row.querySelector("input")) {
      row.style.paddingLeft = ""; row.classList.add("up"); row.classList.toggle("closed", closed);
      row.insertAdjacentHTML("afterbegin", `<button class="cc-tw" type="button" aria-label="Подчаты" title="Свернуть или развернуть подчаты (${kids.length})">${I.tw}</button>`);
      row.querySelector(".cc-tw").onclick = (e) => {
        e.stopPropagation(); shut.has(c.id) ? shut.delete(c.id) : shut.add(c.id);
        localStorage.setItem("cc.shut", JSON.stringify([...shut])); renderTree();
      };
      row.querySelector(".cc-tw").ondblclick = (e) => e.stopPropagation();
    }
    if (fresh) {
      const n = document.createElement("div"); n.className = "cc-row ch on sub"; n.style.setProperty("--d", Math.max(0, k) + 1);
      n.innerHTML = '<span class="nm">Новый подчат</span>'; inner.appendChild(n);
    }
    kids.forEach(x => put(x, Math.max(0, k) + 1, inner));
  };
  list.filter(c => !inside(c)).forEach(c => put(c, d, into));
}
function newSub(c) { newChat(); subOf = c.id; renderTree(); }
function chatRow(c, d) {
  const row = document.createElement("div");
  row.className = "cc-row ch" + (c.id === cur ? " on" : "");
  row.style.setProperty("--d", Math.max(0, d)); if (d < 0) { row.style.paddingLeft = "12px"; row.classList.add("loose"); }
  if (edit?.kind === "chat" && edit.id === c.id) {
    return editRow(Math.max(0, d), "Название чата", (v) => renameChat(c, v), c.title, "ch");
  }
  row.innerHTML = `<span class="nm">${esc(c.title)}</span>` + (ACTIVE(c) ? ring(c.run.pct) : "");
  row.title = c.title + " · " + short(c.cwd) + (ACTIVE(c) ? ` · ${Math.round(c.run.pct)}%` : "");
  row.onclick = () => openChat(c.id);
  row.ondblclick = () => { edit = { kind: "chat", id: c.id }; renderTree(); };
  row.oncontextmenu = (e) => { e.preventDefault(); chatMenu(c, row, e); };
  return row;
}
function editRow(d, ph, done, val = "", cls = "pr") {
  const row = document.createElement("div");
  row.className = "cc-row " + cls; row.style.setProperty("--d", d);
  row.innerHTML = `${cls === "pr" ? I.folder : ""}<input type="text" spellcheck="false" placeholder="${esc(ph)}" value="${esc(val)}">`;
  const inp = row.querySelector("input");
  let fin = false;
  const finish = (ok) => { if (fin) return; fin = true; const v = inp.value.trim(); edit = null; if (ok && v) done(v); else renderTree(); };
  inp.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") finish(true); if (e.key === "Escape") finish(false); });
  inp.addEventListener("blur", () => finish(true));
  return row;
}
async function addProject(name, parent) {
  const r = await api("/api/project", { name, parent, engine: engNow() });
  if (!r.ok) { toast(r.error); renderTree(); return; }
  apply(r); toast(`Проект «${name}» · ${short(r.project.path)}`);
}
async function addFolder() {
  if (!window.pywebview?.api?.pick_folder) { toast("Выбор папки работает в приложении"); return; }
  const p = await window.pywebview.api.pick_folder(S.settings.root ? S.settings.root : null);
  if (!p) return;
  const r = await api("/api/project", { path: p, engine: engNow() });
  if (!r.ok) { toast(r.error); return; }
  apply(r);
}
async function renameProject(p, v) { apply(await api(`/api/project/${p.id}/rename`, { name: v })); }
async function delProject(p) {
  const n = S.chats.filter(c => c.project === p.id).length;
  if (!confirm(`Удалить проект «${p.name}»${n ? ` и его чаты (${n})` : ""} из VG? Сессии Claude Code этих чатов тоже удалятся.\n\nПапки и файлы на диске НЕ удаляются — они останутся на месте.`)) return;
  apply(await api(`/api/project/${p.id}/delete`, {}));
  if (cur && !chatOf(cur)) newChat();
}
async function projAction(p, a, body) {
  const r = await api(`/api/project/${p.id}/${a}`, body || {});
  if (!r.ok) { toast(r.error); return; }
  apply(r);
  if (cur && chatOf(cur)?.archived) newChat();
  return r;
}
async function rebind(p) {
  if (!window.pywebview?.api?.pick_folder) { toast("Выбор папки работает в приложении"); return; }
  const path = await window.pywebview.api.pick_folder(p.path);
  if (!path) return;
  if (await projAction(p, "rebind", { path })) toast(`«${p.name}» теперь в ${short(path)} · старые чаты остались в прежней папке`);
}
const MI = {
  pin: '<svg class="mic2" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 4.5h6l-1 5 3.5 3.5h-11L10 9.5z"/><path d="M12 13v6.5"/></svg>',
  ren: '<svg class="mic2" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16z"/></svg>',
  show: '<svg class="mic2" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2.2h7a2 2 0 0 1 2 2v7.8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/></svg>',
  move: '<svg class="mic2" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 12h12M12 7l5 5-5 5M20 5v14"/></svg>',
  chat: '<svg class="mic2" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>',
  sub: '<svg class="mic2" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 4v9a3 3 0 0 0 3 3h9M14 12l4 4-4 4"/></svg>',
  arch: '<svg class="mic2" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3.5" y="4" width="17" height="5" rx="1.5"/><path d="M5.5 9v9a2 2 0 0 0 2 2h9a2 2 0 0 0 2-2V9M10 13h4"/></svg>',
  back: '<svg class="mic2" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 14L4 9l5-5"/><path d="M4 9h11a5 5 0 0 1 0 10h-3"/></svg>',
  del: '<svg class="mic2" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/></svg>',
};
const item = (v, icon, label, cls = "") => `<button class="mi${cls ? " " + cls : ""}" data-v="${v}">${MI[icon]}<span class="tx">${label}</span></button>`;
function ctx(row, e, html, onPick) {
  document.querySelectorAll(".cc-row.ctxon").forEach(r => r.classList.remove("ctxon"));
  row.classList.add("ctxon");
  openMenu(row, html, (v) => { row.classList.remove("ctxon"); onPick(v); }, { x: e.clientX, y: e.clientY, cls: "ctx" });
}
function projMenu(p, row, e) {
  ctx(row, e, item("ren", "ren", "Переименовать") + item("show", "show", "Показать папку") + item("move", "move", "Изменить папку…")
    + '<div class="sep"></div>' + item("chat", "chat", "Новый чат") + item("sub", "sub", "Подпроект")
    + '<div class="sep"></div>' + item("arch", "arch", "Архивировать") + item("del", "del", "Удалить", "danger"), (v) => {
    if (v === "ren") { edit = { kind: "rproj", id: p.id }; renderTree(); }
    else if (v === "show") projAction(p, "reveal");
    else if (v === "move") rebind(p);
    else if (v === "chat") newChat(p.id);
    else if (v === "sub") { p.open = true; edit = { kind: "proj", parent: p.id }; renderTree(); }
    else if (v === "arch") projAction(p, "archive").then(() => toast(`«${p.name}» в архиве`));
    else if (v === "del") delProject(p);
  });
}
function chatMenu(c, row, e) {
  ctx(row, e, item("sub", "sub", "Новый подчат") + '<div class="sep"></div>' + item("ren", "ren", "Переименовать") + item("arch", "arch", "Архивировать")
    + '<div class="sep"></div>' + item("del", "del", "Удалить", "danger"), async (v) => {
    if (v === "sub") newSub(c);
    else if (v === "ren") { edit = { kind: "chat", id: c.id }; renderTree(); }
    else if (v === "arch") { apply(await api(`/api/chat/${c.id}/archive`, {})); if (cur === c.id) newChat(); toast("Чат в архиве"); }
    else if (v === "del") delChat(c);
  });
}
function archMenu(kind, x, row, e) {
  ctx(row, e, item("back", "back", "Восстановить") + '<div class="sep"></div>' + item("del", "del", "Удалить", "danger"), async (v) => {
    if (kind === "project") { if (v === "back") projAction(x, "restore"); else delProject(x); }
    else if (v === "back") apply(await api(`/api/chat/${x.id}/restore`, {}));
    else delChat(x);
  });
}
async function renameChat(c, v) { apply(await api(`/api/chat/${c.id}/rename`, { title: v })); }
async function delChat(c) {
  if (!confirm(`Удалить чат «${c.title}»?${c.session_id ? " Его сессия Claude Code тоже удалится." : ""}`)) return;
  apply(await api(`/api/chat/${c.id}/delete`, {}));
  if (cur === c.id) newChat();
}
function apply(r) {
  if (!r || !r.ok) return;
  S = { settings: r.settings, projects: r.projects, chats: r.chats, limits: r.limits, local: r.local || S.local, engines: r.engines || S.engines, devices: r.devices || S.devices, grok: r.grok || S.grok, codex: r.codex || S.codex };
  renderTree(); renderOpts();
}

/* ---------- options under the input: folder · model · effort ---------- */
/* ---------- LAI: chat rules are detected and kept by the model itself (update_chat_rules); the UI only shows
   its inline note. Right-click on an attachment can still pin it as base. ---------- */
async function pinFile(cid, path) {
  const r = await api(`/api/chat/${cid}/rules`, { pin: path });
  if (!r || !r.ok) { toast((r && r.error) || "Не закрепил"); return; }
  const i = S.chats.findIndex(x => x.id === r.chat.id); if (i >= 0) S.chats[i] = r.chat;
  toast(`«${base(path)}» закреплён в правилах чата`);
}
function initRules() {
  $("conv").addEventListener("click", async (e) => {     // «Обновил персонализацию: …» → Отменить
    const b = e.target.closest(".cc-undo"); if (!b || !cur) return;
    b.disabled = true;
    const r = await api("/api/lai/persona/undo", { id: b.dataset.undo, chat: cur, msg: b.dataset.mid });
    if (!r || !r.ok) { toast((r && r.error) || "Не отменил"); b.disabled = false; return; }
    if (r.messages) msgs = r.messages;
    renderConv(); toast("Персонализация возвращена");
  });
  $("conv").addEventListener("contextmenu", (e) => {     // an attachment in a LAI chat → pin it as base
    const chip = e.target.closest(".cc-chip[data-f]"), c = cur && chatOf(cur);
    if (!chip || !c || engineOf(c) !== "local") return;
    e.preventDefault();
    ctx(chip, e, item("pin", "pin", "Закрепить в правилах чата"), () => pinFile(c.id, chip.dataset.f));
  });
}

/* the task pill above the composer: % of the current plan (TodoWrite in CC, todo_write in LAI); click = the checklist */
const openTask = new Set();
function renderTask() {
  const el = $("task"), c = cur && chatOf(cur), p = c && c.plan;
  if (!p || !(p.todos || []).length) { el.classList.add("hidden"); el.innerHTML = ""; return; }
  const todos = p.todos, pct = Math.round(p.pct || 0), done = todos.filter(t => t.status === "completed").length;
  const st = (t) => t.status === "completed" ? "done" : t.status === "in_progress" ? "cur" : "todo";
  const curT = todos.find(t => t.status === "in_progress");
  const live = c.status === "running" || c.status === "question";
  const label = done === todos.length ? "Задача выполнена" : curT ? (curT.active || curT.text) : live ? "В работе" : "План задачи";
  const open = openTask.has(c.id);
  el.className = "cc-task" + (open ? " open" : "") + (done === todos.length ? " fin" : "") + (live ? " live" : "");
  el.innerHTML = `<button class="hd" type="button" title="${open ? "Свернуть план" : "Показать весь план"}">
      <span class="ic">${done === todos.length ? '<svg viewBox="0 0 14 14"><path d="M3.9 7.3l2.1 2.1 4.1-4.6"/></svg>' : I.spark}</span>
      <span class="lb">${esc(label)}</span><span class="cnt">${done} из ${todos.length}</span>
      <span class="pbar"><i style="width:${pct}%"></i></span><b>${pct}%</b>${I.chev}</button>
    <div class="det"><div class="in"><ul class="plan">${todos.map(t => `<li class="${st(t)}"><i>${st(t) === "done" ? '<svg viewBox="0 0 14 14"><path d="M3.9 7.3l2.1 2.1 4.1-4.6"/></svg>' : ""}</i><span>${esc(st(t) === "cur" ? (t.active || t.text) : t.text)}</span></li>`).join("")}</ul></div></div>`;
  el.querySelector(".hd").onclick = () => { openTask.has(c.id) ? openTask.delete(c.id) : openTask.add(c.id); renderTask(); };
}
function renderOpts() {
  renderTask();
  const c = cur && chatOf(cur);
  const st = S.settings || {};
  const p = c ? projOf(c.project) : projOf(st.project);
  $("folder").classList.toggle("hidden", !!c);         // the folder is fixed once the chat has started
  const cwd = c ? c.cwd : st.cwd;
  $("folderName").textContent = p ? p.name : short(cwd) === "~" || (!c && st.hub) ? "Без проекта" : base(cwd) || "Папка";
  $("folder").title = "Где работает сессия: " + short(cwd) + (c ? " (папку чата не поменять)" : "");
  const ek = engineOf(c), loc = ek === "local", gk = !!CLI_UI[ek];
  document.getElementById("aiLabel").textContent = ENG_TAB[ek] || "CC";
  $("logoName").textContent = loc ? "Local AI" : gk ? CLI_UI[ek].name : "Claude Code";
  $("effort").classList.toggle("hidden", gk);
  if (gk) {
    const gm = (c && c.model) || st[ek + "_model"] || "default";
    const info = ((S[ek] || {}).models || []).find(m => m.key === gm);
    $("modelName").textContent = info ? info.label : gm;
  } else if (loc) {
    const lm = (c && c.model) || st.local_model || "gpt-oss-20b";
    const info = ((S.local || {}).models || []).find(m => m.key === lm);
    $("modelName").textContent = info ? info.label + (info.installed ? "" : info.downloading ? ` · ${Math.floor(info.pct)}%` : " · не скачана") : lm;
    $("effortName").textContent = L_EFFORTS[(c && c.effort) || st.local_effort] || "medium";
  } else {
    $("modelName").textContent = MODELS[(c && c.model) || st.model] || Object.values(MODELS)[0];
    $("effortName").textContent = EFFORTS[(c && c.effort) || st.effort] || EFFORTS.high;
  }
  // device: «Авто» / Комп / Этот Mac (Settings → Устройства); a started chat shows where it lives
  const D = S.devices || {}, many = (D.devices || []).length > 1;
  $("dev").classList.toggle("hidden", loc || gk || !many);
  const dn = (id) => id === "auto" ? "Авто" : id === "pc" ? "Сервак" : "Виртуалка";
  $("devName").textContent = c ? dn(c.device || "mac") : dn((D.route || {}).cc || "auto");
  $("dev").classList.toggle("fixed", !!c);
  const ultra = !loc && !gk && (c ? !!c.ultra : !!st.ultra);
  $("effortUltra").classList.toggle("hidden", !ultra);
  G().classList.toggle("ultra", ultra);
  renderLimits();
  renderSig();
}

/* ---------- the load signal (Dima, 2026-12-16): how hard this chat's context hits the limit, like phone bars.
   Every step Claude re-reads the whole chat, so the limit a reply costs grows with the context, not with the question.
   Low < 200K tokens, medium 200–500K, high > 500K (Dima, 2026-12-16; or 70 %+ of a smaller window, near auto-compact).
   Click -> a small card: level, a blue bar «312K / 1M», «Сжать» (Claude Code's own /compact); the why sits under (i). */
const SIG_MID = 200_000, SIG_HIGH = 500_000;
const SIG_INFO = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="8.5"/><path d="M12 11v5"/><circle cx="12" cy="7.8" r=".6" fill="currentColor"/></svg>';
const SIG_NAME = ["", "низкая", "средняя", "высокая"];
const kTok = (n) => n >= 1e6 ? (n / 1e6).toFixed(1).replace(".0", "") + "M" : n >= 1e3 ? Math.round(n / 1e3) + "K" : String(n || 0);
function ctxOf(c) {
  const live = (c && c.run && ["running", "question"].includes(c.status) && c.run.ctx) || null;
  return live || (c && c.ctx) || null;
}
function sigLevel(x) {
  if (!x || !x.used) return 1;
  if (x.used >= SIG_HIGH || x.pct >= 70) return 3;
  return x.used >= SIG_MID ? 2 : 1;
}
function renderSig() {
  const b = $("sig"), c = cur && chatOf(cur);
  const on = !!c && engineOf(c) === "claude" && !!c.session_id;
  b.classList.toggle("hidden", !on);
  if (!on) { $("sigPop").classList.add("hidden"); return; }
  const x = ctxOf(c), lv = sigLevel(x);
  b.className = "cc-opt cc-sig lv" + lv;
  b.title = `Нагрузка на лимит: ${SIG_NAME[lv]}` + (x && x.used ? ` · контекст ${kTok(x.used)}` : x && x.compacted ? " · контекст сжат" : "");
  if (!$("sigPop").classList.contains("hidden")) sigPop(true);
}
function sigPop(refresh) {
  const p = $("sigPop"), c = cur && chatOf(cur);
  if (p.parentElement !== $("opts")) $("opts").appendChild(p);   // anchored by CSS to the options row: no coordinates, so
                                                                // the UI zoom (html zoom, Ctrl +/-) can't throw it off-screen
  if (!refresh && !p.classList.contains("hidden")) { p.classList.add("hidden"); return; }
  if (!c) return;
  const x = ctxOf(c), lv = sigLevel(x), busy = ["running", "question", "waiting_backend"].includes(c.status) || !!c.pending;
  const used = (x && x.used) || 0, win = (x && x.window) || 1_000_000, fill = Math.max(used ? 2 : 0, Math.min(100, 100 * used / win));
  p.innerHTML = `<div class="hd"><span class="cc-sigic lv${lv}">${SIG_SVG}</span><b>Нагрузка на лимит: ${SIG_NAME[lv]}</b>
      <span class="inf" tabindex="0">${SIG_INFO}<span class="tipbox">
        <p>Перед каждым шагом Claude заново читает весь чат. Чем длиннее переписка, тем больше лимита уходит на каждый ответ, даже на короткий вопрос.</p>
        <ul class="sc"><li class="lv1"><i></i>Низкая: до ${kTok(SIG_MID)}</li><li class="lv2"><i></i>Средняя: ${kTok(SIG_MID)}–${kTok(SIG_HIGH)}</li><li class="lv3"><i></i>Высокая: больше ${kTok(SIG_HIGH)}</li></ul>
        <p>«Сжать контекст»: Claude коротко перескажет чат и продолжит с того же места, мелкие детали старых сообщений может забыть. Сжать можно, когда Claude закончит ход.</p>
      </span></span></div>
    <div class="sbar"><span class="ln"><i style="width:${fill}%"></i></span><span class="num">${x && x.compacted && !used ? "сжат" : kTok(used) + " / " + kTok(win)}</span></div>
    <button type="button" class="go" ${busy || !used ? "disabled" : ""}>Сжать контекст</button>`;
  p.classList.remove("hidden");
  p.querySelector(".go").onclick = async (e) => {
    e.currentTarget.disabled = true;
    const rr = await api(`/api/chat/${c.id}/compact`, {});
    if (!rr.ok) { toast(rr.error || "Не получилось"); sigPop(true); return; }
    p.classList.add("hidden");
    S = { settings: rr.settings, projects: rr.projects, chats: rr.chats, limits: rr.limits, local: rr.local || S.local, engines: rr.engines || S.engines, devices: rr.devices || S.devices, grok: rr.grok || S.grok, codex: rr.codex || S.codex };
    msgs = rr.messages || msgs;
    renderTree(); renderOpts(); renderConv(); poll();
  };
}
const SIG_SVG = '<svg viewBox="0 0 18 14"><rect class="b1" x="1" y="9" width="4" height="4" rx="1"/><rect class="b2" x="7" y="5" width="4" height="8" rx="1"/><rect class="b3" x="13" y="1" width="4" height="12" rx="1"/></svg>';
let menuFor = null;
function closeMenu() { $("menu").classList.add("hidden"); menuFor?.classList.remove("open", "ctxon"); menuFor = null; }
function openMenu(btn, html, onPick, at) {
  if (menuFor === btn && !at) { closeMenu(); return; }
  closeMenu();
  const m = $("menu"); m.innerHTML = html; m.className = "cc-menu" + (at?.cls ? " " + at.cls : "");
  menuFor = btn; if (!at) btn.classList.add("open");
  // a small window (Dima, 2026-12-08): the menu never runs past the window — it gets the larger side and scrolls inside
  m.style.maxHeight = ""; m.style.overflowY = "auto";
  // the interface scale (zoom on <html>): rects and the window are in screen pixels, top / left are not
  const k = m.getBoundingClientRect().width / m.offsetWidth > 1.02 || m.getBoundingClientRect().width / m.offsetWidth < 0.97 ? (parseFloat(document.documentElement.style.zoom) || 1) : 1;
  let mh = m.offsetHeight; const mw = m.offsetWidth, H = window.innerHeight / k, W = window.innerWidth / k;
  if (at) {
    if (mh > H - 20) { m.style.maxHeight = (H - 20) + "px"; mh = H - 20; }
    m.style.top = Math.max(10, Math.min(H - mh - 10, at.y / k + 2)) + "px";
    m.style.left = Math.max(10, Math.min(W - mw - 10, at.x / k + 2)) + "px";
  } else {
    const q = btn.getBoundingClientRect(), r = { top: q.top / k, bottom: q.bottom / k, left: q.left / k };
    const above = r.top - 16, below = H - r.bottom - 16;
    const up = mh <= above || (mh > below && above > below);
    const room = up ? above : below;
    if (mh > room) { m.style.maxHeight = Math.max(120, room) + "px"; mh = Math.max(120, room); }
    m.style.top = (up ? r.top - mh - 6 : r.bottom + 6) + "px";
    m.style.left = Math.max(10, Math.min(W - mw - 10, r.left)) + "px";
  }
  m.onclick = (e) => { const it = e.target.closest("[data-v]"); if (!it) return; closeMenu(); onPick(it.dataset.v); };
}
function folderMenu() {
  if (cur) { toast("Папка чата закреплена. Для другой папки — «Новый чат»"); return; }
  const st = S.settings;
  let html = '<div class="mh">Проект · папка сессии</div>';
  const walk = (pid, d) => kidsOf(pid).forEach(p => {
    html += `<button class="mi${st.project === p.id ? " on" : ""}" data-v="p:${p.id}" style="padding-left:${10 + d * 16}px">${I.folder}
      <span class="tx">${esc(p.name)}<small>${esc(short(p.path))}</small></span>${I.ok}</button>`;
    walk(p.id, d + 1);
  });
  walk(null, 0);
  if (!st.project && st.cwd && short(st.cwd) !== "~") html += `<button class="mi on" data-v="noop">${I.folder}<span class="tx">${esc(base(st.cwd))}<small>${esc(short(st.cwd))}</small></span>${I.ok}</button>`;
  html += `<button class="mi${!st.project && short(st.cwd) === "~" ? " on" : ""}" data-v="plain"><span class="tx">Без проекта<small>${st.hub ? "чат на сервере · своя папка устройства" : "чат · весь компьютер, папка ~"}</small></span>${I.ok}</button>`;
  html += '<div class="sep"></div>' + (st.hub ? "" : '<button class="mi" data-v="pick"><span class="tx">Другая папка…</span></button>');
  html += '<button class="mi" data-v="new"><span class="tx">Новый проект…</span></button>';
  openMenu($("folder"), html, async (v) => {
    if (v.startsWith("p:")) apply(await api("/api/settings", { project: v.slice(2) }));
    else if (v === "plain") apply(await api("/api/settings", { plain: true }));
    else if (v === "pick") {
      if (!window.pywebview?.api?.pick_folder) { toast("Выбор папки работает в приложении"); return; }
      const p = await window.pywebview.api.pick_folder(st.cwd || null);
      if (p) apply(await api("/api/settings", { cwd: p }));
    } else if (v === "new") { setPanel(true); if (archView) setArchView(false); edit = { kind: "proj", parent: null }; renderTree(); }
  });
}
function devMenu() {
  const c = cur && chatOf(cur);
  if (c) { toast("Чат остаётся там, где начат" + (c.device === "pc" ? " — на серваке" : " — в виртуалке") + ". Для другого — «Новый чат»"); return; }
  const D = S.devices || {}, now = (D.route || {}).cc || "auto";
  const st = (id) => (((D.devices || []).find(d => d.id === id) || {}).modes || {}).cc || {};
  const row = (v, name, note) => `<button class="mi${now === v ? " on" : ""}" data-v="${v}"><span class="tx">${name}<small>${esc(note)}</small></span>${I.ok}</button>`;
  let html = '<div class="mh">Где работает Claude Code</div>';
  html += row("auto", "Авто", "первое свободное по порядку из настроек: " + (D.order || []).map(d => d === "pc" ? "сервак" : "виртуалка").join(" → "));
  (D.devices || []).forEach(d => { const s = st(d.id); html += row(d.id, d.id === "pc" ? "Сервак" : "Виртуалка", s.ok ? (s.free ? s.note : s.note + " · занят") : s.note); });
  openMenu($("dev"), html, async (v) => apply(await api("/api/settings", { device: v })));
}
function pickMenu(btn, items, curV, key) {
  const html = Object.entries(items).map(([k, n]) =>
    `<button class="mi${k === curV ? " on" : ""}" data-v="${k}"><span class="tx">${n}</span>${I.ok}</button>`).join("");
  openMenu(btn, html, async (v) => apply(await api("/api/settings", { [key]: v, chat: cur })));
  $("menu").classList.add("slim");
}
/* AI group in the top bar (app.js VG.group): CC · LAI · (Codex later) — only engines that are installed/connected */
const ENG_TAB = { claude: "CC", local: "LAI", grok: "GROK", codex: "Codex", pc: "PC" };
/* CLI engines signed in with the user's own subscription (cc.py CLI) */
const CLI_UI = {
  grok: { name: "Grok", plan: "Grok Build", installMsg: "Ставлю Grok — около минуты. Потом нужно будет войти своей подпиской",
          loginMsg: "Открыл Терминал: войди в браузере своей подпиской SuperGrok и вернись сюда" },
  codex: { name: "Codex", plan: "аккаунт ChatGPT", installMsg: "Ставлю Codex — около минуты. Потом нужно будет войти своим ChatGPT",
           loginMsg: "Открыл Терминал: войди в браузере своим аккаунтом ChatGPT и вернись сюда" },
};
function engineItems() {          // fixed order, all installed engines, the current one highlighted
  const now = engineOf(cur && chatOf(cur));
  return (S.engines || [{ key: "claude", tab: "CC", title: "Claude Code", ready: true }])
    .filter(e => e.ready || e.runtime || e.soon || e.connect)
    .filter(e => e.key !== "img" && VG.prefs.on("cc"))            // IMG lives in PH now (2026-12-16)
    .sort((a, b) => VG.prefs.rank("ai", a.key) - VG.prefs.rank("ai", b.key))    // Settings → Персонализация
    .map(e => e.soon ? { k: e.key, b: e.tab, on: false, small: "по коду", title: e.title } :
      e.connect ? { k: e.key, b: e.tab, on: VG.mode === "cc" && e.key === now, small: e.installing ? "ставится…" : "подключить",
                    title: e.title + " — нажми, чтобы подключить" } :
                 ({ k: e.key, b: e.tab, on: e.key === "img" ? VG.mode === "img" : VG.mode === "cc" && e.key === now,
                 small: e.key === "pc" && !e.online ? "VPN выкл" : e.ready ? "" : e.downloading ? `${Math.floor(e.pct || 0)}%` : "не скачана",
                 title: e.title + (e.ready ? "" : e.downloading ? ` — качается ${Math.floor(e.pct || 0)}%` : " — модель не скачана") }));
}
async function selectEngine(k) {
  if ((S.engines || []).find(e => e.key === k)?.soon) { VG.hub?.openPair(); return; }   // not this Mac's: connect a server by code
  if (k === "img") { VG.switchMode("img"); return; }            // IMG is its own view (img.js), not a chat engine
  if (CLI_UI[k]) cliConnect(k);
  const c = cur && chatOf(cur);
  apply(await api("/api/settings", { engine: k }));
  if (VG.mode !== "cc") VG.switchMode("cc");
  if (c && engineOf(c) !== k) newChat();      // a chat keeps its engine: the other engine starts a fresh chat
  else renderOpts();
}
/* Grok / Codex: the user's own subscription through the vendor's CLI. Not installed -> install; installed, not signed in
   -> Terminal with `<cli> login` (the browser opens, the user signs in there). VG never sees the password. */
async function cliConnect(k, force) {
  const g = S[k] || {}, U = CLI_UI[k];
  if (g.installed && g.logged_in && !force) return;
  if (!g.installed) {
    if (g.installing) { toast(U.name + " ставится, минуту…"); return; }
    const r = await api(`/api/${k}/install`, {});
    toast(r.ok ? U.installMsg : r.error);
    if (r[k]) S[k] = r[k];
    cliWatch(k);
    return;
  }
  cliLoginMenu(k);
}
/* How to sign in: Grok — the Grok account (SuperGrok / X), the Cursor account, or the user's own xAI API key;
   Codex — the ChatGPT plan or an OpenAI API key. Grok Bot is xAI's separate app: nothing outside it can sign in to it. */
const CENTER = () => ({ x: window.innerWidth / 2 - 150, y: window.innerHeight / 3 });
function cliLoginMenu(k) {
  const U = CLI_UI[k], ms = $("model"), vis = !!(ms && ms.offsetParent);
  const item = (v, t, s) => `<button class="mi" data-v="${v}"><span class="tx">${t}<small>${s}</small></span></button>`;
  const html = `<div class="mh">${U.name} · как войти</div>` + (k === "grok"
    ? item("s:grok", "Аккаунт Grok", "SuperGrok / X · в окне выбери «Sign in with Grok»")
      + item("s:cursor", "Аккаунт Cursor", "тариф Cursor · в окне выбери «Sign in with Cursor»")
      + item("key", "Ключ API xAI", "оплата за запросы · ключ с console.x.ai")
      + `<div class="sep"></div><div class="mh" style="text-transform:none;letter-spacing:0">Grok Bot — отдельное приложение xAI, войти в него отсюда нельзя</div>`
    : item("s:chatgpt", "Подписка ChatGPT", "Plus / Pro · войти в браузере")
      + item("key", "Ключ API OpenAI", "оплата за запросы · ключ с platform.openai.com"));
  openMenu(vis ? ms : $("menu"), html, async (v) => {
    if (v === "key") return cliKeyMenu(k, vis ? ms : null);
    const r = await api(`/api/${k}/${k === "grok" ? "relogin" : "login"}`, {});
    toast(r.ok ? (k === "grok" ? `Открыл вход: в окне выбери «Sign in with ${v === "s:cursor" ? "Cursor" : "Grok"}» (Enter) и войди в браузере`
                               : U.loginMsg) : r.error);
    if (r[k]) S[k] = r[k];
    k === "grok" ? cliWatchPlan() : cliWatch(k);
  }, vis ? undefined : CENTER());
}
function cliKeyMenu(k, btn) {
  const html = `<div class="mh">${k === "grok" ? "Ключ API xAI" : "Ключ API OpenAI"}</div>
    <div style="padding:4px 10px 8px"><input id="cc-apikey" type="password" autocomplete="off" spellcheck="false" placeholder="${k === "grok" ? "xai-…" : "sk-…"}"
      style="width:260px;padding:8px 10px;border-radius:8px;border:1px solid #333;background:#111;color:#fff;font:inherit"></div>
    <button class="mi" data-v="save"><span class="tx">Сохранить ключ<small>хранится только на этом компьютере</small></span></button>`;
  let key = "";
  openMenu(btn || $("menu"), html, async (v) => {
    if (v !== "save") return;
    const r = await api(`/api/${k}/apikey`, { key });
    toast(r.ok ? `${CLI_UI[k].name}: ключ сохранён` : r.error);
    if (r[k]) S[k] = r[k];
    if (r.ok) load();
  }, btn ? undefined : CENTER());
  const inp = $("cc-apikey");
  if (inp) {
    inp.oninput = () => { key = inp.value; };
    inp.onkeydown = (e) => { if (e.key === "Enter") $("menu").querySelector('[data-v="save"]')?.click(); };
    setTimeout(() => inp.focus(), 30);
  }
}
const cliTimer = {};
function cliWatch(k) {          // poll until installed + signed in (install ~1 min, sign-in up to a few minutes)
  clearInterval(cliTimer[k]);
  let n = 0;
  cliTimer[k] = setInterval(async () => {
    const r = await api(`/api/${k}/check`, {}).catch(() => null);
    if (r?.[k]) {
      const was = S[k] || {};
      S[k] = r[k];
      if (!was.installed && r[k].installed && !r[k].logged_in) cliConnect(k);      // installed -> sign in next
      if (r[k].installed && r[k].logged_in) { clearInterval(cliTimer[k]); toast(CLI_UI[k].name + " подключён"); load(); }
    }
    if (++n > 120) clearInterval(cliTimer[k]);
  }, 5000);
}
function cliWatchPlan() {      // after «Войти через SuperGrok»: poll until the CLI signs in with a paid Grok plan
  clearInterval(cliTimer.plan);
  let n = 0;
  cliTimer.plan = setInterval(async () => {
    const r = await api("/api/grok/check", {}).catch(() => null);
    if (r?.grok) {
      S.grok = r.grok;
      if (r.grok.logged_in && !r.grok.wrong_plan) {
        clearInterval(cliTimer.plan);
        toast("Grok подключён" + (r.grok.tier ? ": " + r.grok.tier : "") + ". Нажми «Повторить»");
        renderConv();
      }
    }
    if (++n > 72) clearInterval(cliTimer.plan);
  }, 5000);
}
function cliModelMenu(k) {
  const c = cur && chatOf(cur), curV = (c && c.model) || S.settings[k + "_model"] || "default";
  const g = S[k] || {}, U = CLI_UI[k];
  let html = `<div class="mh">${U.name} · ${U.plan}</div>`;
  (g.models || [{ key: "default", label: U.name }]).forEach(m => {
    html += `<button class="mi${m.key === curV ? " on" : ""}" data-v="${esc(m.key)}"><span class="tx">${esc(m.label)}${m.note ? `<small>${esc(m.note)}</small>` : ""}</span>${I.ok}</button>`;
  });
  html += `<div class="sep"></div><button class="mi" data-v="relogin"><span class="tx">Войти заново<small>другой аккаунт или вход истёк</small></span></button>`;
  openMenu($("model"), html, async (v) => {
    if (v === "relogin") return cliLoginMenu(k);
    apply(await api("/api/settings", { model: v, chat: cur }));
  });
}
const grokConnect = (force) => cliConnect("grok", force);
function tabClick() {
  if (VG.mode === "cc") return;
  if (VG.prefs.on("cc")) VG.switchMode("cc");
}
function localModelMenu() {
  const c = cur && chatOf(cur), curV = (c && c.model) || S.settings.local_model;
  const ms = (S.local || {}).models || [];
  const L = S.local || {};
  let html = `<div class="mh">Локальные модели${L.win ? "" : " (MLX)"}</div>`;
  ms.forEach(m => {
    if (m.installed) html += `<button class="mi${m.key === curV ? " on" : ""}" data-v="${m.key}"><span class="tx">${esc(m.label)}<small>${gb(m.total)} · контекст ${Math.round(m.ctx / 1024)}K</small></span>${I.ok}</button>`;
    else if (m.downloading) html += `<button class="mi off" data-v="noop"><span class="tx">${esc(m.label)}<small>качается ${Math.floor(m.pct)}% · ${gb(m.bytes)} из ${gb(m.total)}</small></span></button>`;
  });
  const sg = (L.suggest || []).map(s => [s, ms.find(m => m.key === s.key)]).filter(x => x[1]);
  if (sg.length) {
    html += `<div class="sep"></div><div class="mh">Подходят этому компьютеру</div>`;
    sg.forEach(([s, m]) => { html += `<button class="mi" data-v="dl:${m.key}"><span class="tx">Скачать ${esc(m.label)}${s.match ? ` · ${s.match} баллов` : ""}<small>${gb(m.total)}${s.note ? " · " + esc(s.note) : " · в фоне, докачивается"}</small></span></button>`; });
  }
  const lw = L.where || "mac";
  if (!L.win) html += `<div class="sep"></div><div class="mh">Где считать</div>`
    + `<button class="mi${lw === "mac" ? " on" : ""}" data-v="where:mac"><span class="tx">MacBook<small>модель грузится сюда</small></span>${I.ok}</button>`
    + `<button class="mi${lw === "pc" ? " on" : ""}" data-v="where:pc"><span class="tx">Компьютер<small>сервер модели на компе (порт 8791)</small></span>${I.ok}</button>`;
  const srv = (S.local || {}).server || {};
  if (srv.state === "ready" || srv.state === "starting")
    html += `<div class="sep"></div><button class="mi" data-v="stop"><span class="tx">Выгрузить из памяти<small>${srv.state === "ready" ? "загружена" + (srv.load_s ? ` за ${srv.load_s} с` : "") + " · сама выгрузится через 5 мин простоя" : "загружается…"}</small></span></button>`;
  openMenu($("model"), html, async (v) => {
    if (v === "noop") return;
    if (v.startsWith("where:")) { const r = await api("/api/local/where", { where: v.slice(6) }); if (r.local) S.local = r.local; if (!r.ok) toast(r.error); renderOpts(); return; }
    if (v.startsWith("dl:")) { const r = await api("/api/local/download", { model: v.slice(3) }); if (!r.ok) toast(r.error); else { S.local = r.local; renderOpts(); poll(); } return; }
    if (v === "stop") { const r = await api("/api/local/stop", {}); if (!r.ok) toast(r.error); else { S.local = r.local; renderOpts(); } return; }
    apply(await api("/api/settings", { model: v, chat: cur }));
  });
}
async function modelMenu() {
  if (engineOf(cur && chatOf(cur)) === "local") return localModelMenu();
  if (CLI_UI[engineOf(cur && chatOf(cur))]) return cliModelMenu(engineOf(cur && chatOf(cur)));
  try { setModels((await api("/api/models")).model_list); } catch {}      // a model may have come out since the page opened
  const curV = (cur && chatOf(cur)?.model) || S.settings.model;
  const html = MODEL_GROUPS.map(([g, list], i) => (i ? '<div class="sep"></div>' : "") + `<div class="mh">${esc(g)}</div>` +
    list.map(([k, n, note]) => `<button class="mi${k === curV ? " on" : ""}" data-v="${k}"><span class="tx">${esc(n)}${note ? `<small>${esc(note)}</small>` : ""}</span>${I.ok}</button>`).join("")).join("");
  openMenu($("model"), html, async (v) => apply(await api("/api/settings", { model: v, chat: cur })));
  $("menu").classList.add("cc-models");
}
function effortMenu() {
  const c = cur && chatOf(cur), on = c ? !!c.ultra : !!S.settings.ultra;
  if (engineOf(c) === "local") {          // gpt-oss reasoning: low / medium / high, no Ultra
    pickMenu($("effort"), localFamily(c) === "qwen" ? Q_EFFORTS : L_EFFORTS, (c && c.effort) || S.settings.local_effort, "effort");
    $("menu").insertAdjacentHTML("afterbegin", '<div class="mh">Рассуждение</div>');
    return;
  }
  pickMenu($("effort"), EFFORTS, (c && c.effort) || S.settings.effort, "effort");
  const m = $("menu"), h0 = m.offsetHeight;
  m.insertAdjacentHTML("beforeend", `<div class="sep"></div><button class="mi ut${on ? " on" : ""}" data-u="1" title="Ultracode поверх любого уровня"><span class="tx">Ultra</span><span class="sw"><i></i></span></button>`);
  if (menuFor && m.getBoundingClientRect().top < $("effort").getBoundingClientRect().top)      // it opened upwards: make room for the added row
    m.style.top = Math.max(10, parseFloat(m.style.top) - (m.offsetHeight - h0)) + "px";
  const pick = m.onclick;
  m.onclick = async (e) => {
    const t = e.target.closest("[data-u]");
    if (!t) return pick(e);
    const v = !t.classList.contains("on");
    t.classList.toggle("on", v);                     // the menu stays open: it is a switch, not a choice
    apply(await api("/api/settings", { ultra: v, chat: cur }));
  };
}

/* ---------- conversation ---------- */
const openWork = new Set();          // chats whose progress block is expanded
const fmtEta = (sec) => sec == null ? "" : sec < 60 ? "меньше минуты" : sec < 3600 ? `≈ ${Math.round(sec / 60)} мин`
  : `≈ ${Math.floor(sec / 3600)} ч ${Math.round(sec % 3600 / 60)} мин`;
function workHtml(c) {
  const run = c.run || {};
  if (c.status === "interrupted") {   // the VPN kill-switch cut this turn
    const pct = run.pct != null ? ` · было ${Math.round(run.pct)}%` : "";
    return `<div class="cc-work idle err vpn"><div class="top"><span class="tog">${I.spark}</span><span class="act">${esc(c.status_text || "Прервано: VPN")}</span></div>
      <div class="sub">VPN ушёл из CA/US — сеть Windows отключена, Windows во сне${pct}. Когда VPN CA/US вернётся, продолжу ту же сессию.</div>
      <div class="cont"><button class="btn cc-cont" data-cont="1">Продолжить</button></div></div>`;
  }
  if (c.status === "error" && c.wrong_plan) {   // Grok CLI signed in with a free (Cursor) account, not the user's SuperGrok
    const g = S.grok || {}, acct = g.account ? ` (${esc(g.account)}${g.tier ? ", " + esc(g.tier) : ""})` : "";
    return `<div class="cc-work idle err limit"><div class="top"><span class="tog">${I.spark}</span><span class="act">Лимит Grok исчерпан: тариф Free</span></div>
      <div class="sub">Программа Grok (Grok Build) теперь считает лимит по тарифу Cursor${acct}, а подписка SuperGrok на неё не действует. Можно войти другим аккаунтом (Grok или Cursor с платным тарифом) или своим ключом API xAI — «Сменить вход». Потом «Повторить».</div>
      <div class="cont"><button class="btn cc-cont" data-grok-relogin="1">Сменить вход</button> <button class="btn cc-cont" data-cont="1">Повторить</button></div></div>`;
  }
  if (c.status === "error" && c.limit_hit) {   // LAI ran out of steps: resume the same task with a fresh budget
    const pct = run.pct != null ? ` · сделано ${Math.round(run.pct)}%` : "";
    return `<div class="cc-work idle err limit"><div class="top"><span class="tog">${I.spark}</span><span class="act">${esc(c.status_text || "Лимит шагов исчерпан")}</span></div>
      <div class="sub">Задача не закончена${pct}. «Продолжить» — продолжу с того же места, с новым запасом шагов (или напиши «продолжай»).</div>
      <div class="cont"><button class="btn cc-cont" data-cont="1">Продолжить</button></div></div>`;
  }
  const has = run.pct != null;
  if (!has) {      // nothing from Claude yet (e.g. waiting for the backend): just the star and the status
    const line = c.status === "error" ? (c.status_text || "Ошибка") : c.status === "waiting_backend" ? (c.status_text || "Ожидает подключения Claude Code") : (run.action || c.status_text || "Работает");
    return `<div class="cc-work idle${c.status === "error" ? " err" : ""}"><div class="top"><span class="tog">${I.spark}</span><span class="act">${esc(line)}</span></div>
      ${c.status === "waiting_backend" && engineOf(c) === "claude" ? `<div class="sub">Сообщение сохранено · ${c.wait === "pc_vpn" ? "отправлю сам, как только на серваке поднимется VPN" : c.wait === "vm_off" ? "отправлю сам, как только включишь виртуалку. Можно писать ещё и в другие чаты" : c.wait === "login" ? "отправлю сам, как только войдёшь. Окно входа откроется в виртуалке" : c.wait === "turn" ? "отправлю сразу после этого ответа" : c.wait === "app" ? "отправлю сам, как только приложение закончит" : c.wait === "vm_vpn" ? "отправлю сам, как только в виртуалке включится VPN CA/US" : c.device === "hub" ? "отправлю на сервер" : "отправлю, когда Claude Code будет готов"}</div>${c.wait === "login" ? '<div class="cont"><button class="btn cc-cont" data-cclogin="1">Войти</button></div>' : ""}` : ""}
      ${c.status === "running" && engineOf(c) === "local" && /Запускаю модель/.test(run.action || "") ? '<div class="sub">Local AI загружается в память — обычно до минуты</div>' : ""}${ctxHtml(c)}</div>`;
  }
  const pct = Math.round(run.pct), todos = run.todos || [];
  const st = (t) => t.status === "completed" ? "done" : t.status === "in_progress" ? "cur" : "todo";
  const left = c.status === "question" ? "Ждёт твоего ответа" : run.eta != null ? "Осталось " + fmtEta(run.eta) : "";
  return `<div class="cc-work${openWork.has(c.id) ? " open" : ""}" data-c="${c.id}">
    <div class="top"><button class="tog" title="Подробнее">${I.spark}${I.chev}</button>
      <span class="act">${esc(run.action || "Работает")}</span>
      <span class="prog"><b>${pct}%</b><span class="pbar"><i style="width:${pct}%"></i></span></span></div>
    <div class="det"><div class="in">
      <ul class="plan">${todos.map(t => `<li class="${st(t)}"><i>${st(t) === "done" ? '<svg viewBox="0 0 14 14"><path d="M3.9 7.3l2.1 2.1 4.1-4.6"/></svg>' : ""}</i><span>${esc(st(t) === "cur" ? (t.active || t.text) : t.text)}</span></li>`).join("")}</ul>
      ${left ? `<div class="eta">${esc(left)}</div>` : ""}${ctxHtml(c)}</div></div></div>`;
}
function ctxHtml(c) {      // context usage (+ speed for the local model)
  const x = (c.run || {}).ctx, tps = (c.run || {}).tps;
  if (!x || !x.used) return "";
  const k = (n) => n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e3 ? Math.round(n / 1e3) + "K" : String(n);
  return `<div class="ctxl">Контекст ${Math.round(x.pct)}% · ${k(x.used)} из ${k(x.window)}${tps ? ` · ${tps} ток/с` : ""}</div>`;
}
/* ---------- media cards: a video/audio/image the assistant made or named, playable right in the chat ---------- */
const mediaUrl = (p) => "/cc/api/media?path=" + encodeURIComponent(p);
const fmtSize = (b) => b >= 1e9 ? (b / 1e9).toFixed(2).replace(".", ",") + " ГБ" : b >= 1e6 ? Math.round(b / 1e6) + " МБ" : Math.max(1, Math.round(b / 1e3)) + " КБ";
const fmtDur = (s) => { if (!isFinite(s) || s <= 0) return ""; s = Math.round(s); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = String(s % 60).padStart(2, "0"); return h ? `${h}:${String(m).padStart(2, "0")}:${x}` : `${m}:${x}`; };
I.reveal = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2.2h7a2 2 0 0 1 2 2v7.8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/><path d="M10 14h5M13 11.5l2.5 2.5-2.5 2.5"/></svg>';
I.play = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M14 4h6v6M20 4l-8.5 8.5"/><path d="M18 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4"/></svg>';
I.copy = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="8.5" y="8.5" width="11" height="11" rx="2.2"/><path d="M15.5 8.5V6.5a2 2 0 0 0-2-2h-7a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h2"/></svg>';
function mediaCard(f, key) {
  const el = document.createElement("div");
  el.className = "cc-media " + f.kind + (f.playable ? "" : " noplay");
  el.dataset.k = key;
  const meta = `<span class="sz">${fmtSize(f.size)}</span><span class="dur"></span>`;
  const body = !f.playable ? `<div class="np">${I.file || ""}<span>Этот формат встроенный плеер не играет — «Открыть» запустит его в плеере по умолчанию</span></div>`
    : f.kind === "video" ? `<video controls preload="metadata" playsinline src="${mediaUrl(f.path)}"></video>`
    : f.kind === "audio" ? `<audio controls preload="metadata" src="${mediaUrl(f.path)}"></audio>`
    : `<img loading="lazy" alt="" src="${mediaUrl(f.path)}">`;
  el.innerHTML = `${body}<div class="mbar"><div class="nm" title="${esc(f.path)}"><b>${esc(f.name)}</b><small>${meta}</small></div>
    <div class="acts"><button type="button" data-a="open" title="Открыть в плеере по умолчанию (QuickTime)">${I.play}<span>Открыть</span></button>
    <button type="button" data-a="reveal" title="Открыть папку и выделить файл">${I.reveal}<span>Показать в Finder</span></button>
    <button type="button" class="ic" data-a="copy" title="Скопировать путь">${I.copy}</button></div></div>`;
  const v = el.querySelector("video, audio");
  if (v) v.addEventListener("loadedmetadata", () => {
    const d = fmtDur(v.duration), r = v.videoWidth ? `${v.videoWidth}×${v.videoHeight}` : "";
    el.querySelector(".dur").textContent = [d, r].filter(Boolean).map(x => " · " + x).join("");
    if (v.videoWidth && v.videoHeight > v.videoWidth) el.classList.add("tall");       // vertical reels: narrower
  });
  if (v) v.addEventListener("error", () => { el.classList.add("noplay"); });
  el.querySelector(".acts").onclick = async (e) => {
    const b = e.target.closest("[data-a]"); if (!b) return;
    if (b.dataset.a === "copy") {
      if (window.pywebview?.api?.copy) window.pywebview.api.copy(f.path); else navigator.clipboard?.writeText(f.path);
      toast("Путь скопирован"); return;
    }
    const r = await api("/api/media/open", { path: f.path, how: b.dataset.a });
    if (!r.ok) toast(r.error || "Не получилось");
  };
  return el;
}
/* a link to a file in an answer: VG's own viewer, nothing is started */
document.addEventListener("click", async (e) => {
  const a = e.target.closest?.("a.md-f"); if (!a) return;
  e.preventDefault();
  const r = await api(`/api/file?chat=${encodeURIComponent(cur || "")}&path=${encodeURIComponent(a.dataset.f)}`).catch(x => ({ ok: false, error: x.message }));
  if (r.ok) VG.fview.open({ d: "local", p: r.p, name: r.name, size: r.size }); else toast(r.error || "Не получилось открыть");
});
let convFor = null;
/* replies, quotes, edits (Dima, 2026-12-07): any chat, any AI. reply = {id, role, text, quote?} waits above the input;
   editing = the id of the user's message being rewritten in place. */
let reply = null, editing = null;
const I_REPLY = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 8L5 12.5l5 4.5"/><path d="M5.5 12.5H14a5 5 0 0 1 5 5V19"/></svg>';
const I_COPY = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="8.5" y="8.5" width="11" height="11" rx="2.2"/><path d="M15.5 8.5V6.7a2.2 2.2 0 0 0-2.2-2.2H6.7a2.2 2.2 0 0 0-2.2 2.2v6.6a2.2 2.2 0 0 0 2.2 2.2h1.8"/></svg>';
function rqHtml(r) {
  if (!r) return "";
  const who = r.quote ? "Фрагмент" : r.role === "assistant" ? "Ответ ИИ" : "Твоё сообщение";
  return `<div class="cc-rq" data-goto="${esc(r.id || "")}">${I_REPLY}<span><b>${who}</b> ${esc(r.text || "")}</span></div>`;
}
function setReply(r) {
  reply = r;
  const b = $("reply");
  b.classList.toggle("hidden", !r);
  b.innerHTML = r ? rqHtml(r) + `<button type="button" class="x" title="Убрать">${I.del}</button>` : "";
  if (r) { b.querySelector(".x").onclick = () => setReply(null); setTimeout(() => $("text").focus(), 30); }
}
function msgActs(m) {
  const user = m.role === "user", busy = (() => { const c = cur && chatOf(cur); return c && c.status === "running"; })();
  return `<div class="cc-acts">` +
    `<button type="button" data-act="reply" title="Ответить на это сообщение">${I_REPLY}</button>` +
    (user && !busy && m.kind !== "answer" ? `<button type="button" data-act="edit" title="Изменить и отправить заново">${I.pen}</button>` : "") +
    (m.text ? `<button type="button" data-act="copy" title="Скопировать текст">${I_COPY}</button>` : "") + `</div>`;
}
function copyText(t) {
  if (window.pywebview?.api?.copy) window.pywebview.api.copy(t); else navigator.clipboard?.writeText(t);
  toast("Скопировано");
}
async function saveEdit(m, val) {
  const r = await api(`/api/chat/${cur}/edit`, { mid: m.id, text: val });
  if (!r.ok) { toast(r.error); return; }
  editing = null;
  S = { settings: r.settings, projects: r.projects, chats: r.chats, limits: r.limits, local: r.local || S.local, engines: r.engines || S.engines, devices: r.devices || S.devices, grok: r.grok || S.grok, codex: r.codex || S.codex };
  msgs = r.messages || [];
  renderConv(); renderTree(); poll();
}
function wireMsg(el, m) {
  el.dataset.mid = m.id;
  el.querySelectorAll("[data-act]").forEach(b => b.onclick = (e) => {
    e.stopPropagation();
    const a = b.dataset.act;
    if (a === "reply") setReply({ id: m.id, role: m.role, text: (m.text || "").replace(/\s+/g, " ").slice(0, 280) });
    else if (a === "copy") copyText(m.text || "");
    else if (a === "edit") { editing = m.id; renderConv(); }
  });
  const rq = el.querySelector(".cc-rq[data-goto]");
  if (rq) rq.onclick = () => {
    const t = rq.dataset.goto && $("conv").querySelector(`[data-mid="${CSS.escape(rq.dataset.goto)}"]`);
    if (t) { t.scrollIntoView({ behavior: "smooth", block: "center" }); t.classList.add("flash"); setTimeout(() => t.classList.remove("flash"), 1200); }
  };
  if (editing === m.id) {
    const ta = el.querySelector("textarea.cc-edit");
    const fit = () => { ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight, 320) + "px"; };
    fit(); ta.addEventListener("input", fit);
    setTimeout(() => { ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); }, 20);
    el.querySelector("[data-ed=cancel]").onclick = () => { editing = null; renderConv(); };
    el.querySelector("[data-ed=save]").onclick = () => saveEdit(m, ta.value);
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); editing = null; renderConv(); }
      else if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); saveEdit(m, ta.value); }
    });
  }
}
/* select any text in the chat -> «Спросить»: the fragment goes above the input as a quote */
function selInConv() {
  const s = window.getSelection();
  if (!s || s.isCollapsed || !s.rangeCount) return null;
  const box = $("conv"), r = s.getRangeAt(0);
  if (!box.contains(r.commonAncestorContainer)) return null;
  const t = s.toString().trim();
  if (!t) return null;
  const n = r.startContainer.nodeType === 1 ? r.startContainer : r.startContainer.parentElement;
  return { text: t, rect: r.getBoundingClientRect(), msg: n?.closest?.("[data-mid]") };
}
function selPop() {
  let p = document.getElementById("cc-selpop");
  const s = selInConv();
  if (!s || editing) { p?.classList.add("hidden"); return; }
  if (!p) {
    p = document.createElement("div");
    p.id = "cc-selpop"; p.className = "cc-selpop hidden";
    p.innerHTML = `<button type="button" data-s="ask">${I_REPLY}<span>Спросить</span></button><button type="button" data-s="copy">${I_COPY}</button>`;
    p.addEventListener("mousedown", (e) => e.preventDefault());           // keep the selection while clicking
    p.onclick = (e) => {
      const b = e.target.closest("[data-s]"), cur2 = selInConv();
      if (!b || !cur2) return;
      if (b.dataset.s === "copy") copyText(cur2.text);
      else {
        const m = msgs.find(x => x.id === cur2.msg?.dataset.mid);
        setReply({ id: m?.id || null, role: m?.role || "assistant", quote: cur2.text.slice(0, 4000), text: cur2.text.replace(/\s+/g, " ").slice(0, 280) });
      }
      window.getSelection()?.removeAllRanges(); p.classList.add("hidden");
    };
    document.body.appendChild(p);
  }
  p.classList.remove("hidden");
  const w = p.offsetWidth || 150;
  p.style.left = Math.max(8, Math.min(innerWidth - w - 8, s.rect.left + s.rect.width / 2 - w / 2)) + "px";
  p.style.top = Math.max(8, s.rect.top - 44) + "px";
}
function renderConv() {
  const box = $("conv");
  if (convFor === cur && !editing && selInConv()) { clearTimeout(renderConv._t); renderConv._t = setTimeout(renderConv, 700); return; }   // don't wipe a selection mid-read
  const keep = new Map();                // live players survive re-renders (polls): no restart mid-video
  box.querySelectorAll(".cc-media[data-k]").forEach(el => keep.set(el.dataset.k, el));
  const stick = convFor !== cur || box.scrollHeight - box.scrollTop - box.clientHeight < 120;
  const top = box.scrollTop;
  if (convFor !== cur) { editing = null; setReply(null); }
  const edVal = box.querySelector("textarea.cc-edit")?.value;      // a poll mid-edit keeps what's typed
  // What is already on screen stays as it is: rebuilding it replayed every message's entrance animation each few
  // seconds while anything ran (Dima, 2026-12-25). Only new or changed pieces are made, and changed ones come in quietly.
  const old = new Map();
  if (convFor === cur) [...box.children].forEach(el => { if (el._key) old.set(el._key, el); });
  const row = [];
  const put = (key, sig, el) => { el._key = key; el._sig = sig; if (old.has(key)) el.classList.add("still"); row.push(el); };
  convFor = cur;
  const c = cur && chatOf(cur);
  const busyNow = !!c && c.status === "running";
  msgs.forEach(m => {
    const sig = editing === m.id ? null : JSON.stringify([m, busyNow, m.kind === "compact" && c ? [c.pending, c.compacting, c.status] : 0]);
    const had = old.get("m" + m.id);
    if (had && sig && had._sig === sig) { row.push(had); return; }
    const el = document.createElement("div");
    el.className = "cc-msg " + (m.role === "user" ? "u" : "a");
    if (m.role === "user" && editing === m.id) {
      el.classList.add("editing");
      el.innerHTML = `<div class="cc-editbox"><textarea class="cc-edit" spellcheck="false">${esc(edVal ?? m.text ?? "")}</textarea>` +
        `<div class="row"><span>Всё, что ниже, заменится новым ответом</span><button type="button" data-ed="cancel">Отмена</button><button type="button" class="go" data-ed="save">Отправить</button></div></div>`;
    } else if (m.role === "user" && m.kind === "compact") {   // «Сжать» in the load signal -> one quiet line
      el.className = "cc-msg note";
      const wait = c && (c.pending === m.id || (c.compacting && c.status !== "done"));
      el.innerHTML = `<div class="cc-note"><span>${wait ? "Сжимаю контекст…" : "Контекст сжат · расход снова низкий"}</span></div>`;
    } else if (m.role === "user") {
      el.innerHTML = rqHtml(m.reply) + (m.text ? `<div class="bub${m.kind === "answer" ? " ans" : ""}">${esc(m.text)}</div>` : "") +
        (m.files?.length ? `<div class="files">${m.files.map(f => `<span class="cc-chip" data-f="${esc(f)}" title="${esc(f)}">${I.file}<span>${esc(base(f))}</span></span>`).join("")}</div>` : "") +
        (m.edited ? `<div class="cc-edited">изменено</div>` : "") + msgActs(m);
    } else if (m.role === "note") {
      el.className = "cc-msg note" + (m.kind === "fold" ? " fold" : "") + (m.undone ? " undone" : "");
      const undo = m.kind === "persona" && m.undo ? (m.undone ? '<i>отменено</i>' : `<button class="cc-undo" data-undo="${esc(m.undo)}" data-mid="${esc(m.id)}">Отменить</button>`) : "";
      el.innerHTML = `<div class="cc-note"><span>${esc(m.text)}</span>${undo}</div>`;
    }
    else {
      el.innerHTML = `<div class="cc-say">${I.spark}<div class="tx md-on">${VG.md(m.text)}</div></div>`;   // Markdown (md.js, escaped first)
      if (m.media_info?.length) {
        const wrap = document.createElement("div");
        wrap.className = "cc-medias";
        m.media_info.forEach(f => { const k = m.id + "|" + f.path; wrap.appendChild(keep.get(k) || mediaCard(f, k)); });
        el.querySelector(".tx").appendChild(wrap);
      }
      if (m.role === "assistant") el.insertAdjacentHTML("beforeend", msgActs(m));
    }
    if (m.role === "user" || m.role === "assistant") wireMsg(el, m);
    put("m" + m.id, sig, el);
  });
  const work = c && c.status !== "done" ? workHtml(c) : "";
  if (work && old.get("work")?._sig === work) row.push(old.get("work"));
  else if (work) {
    const el = document.createElement("div");
    el.className = "cc-msg a";
    el.innerHTML = work;
    put("work", work, el);
    const lb = el.querySelector("[data-cclogin]");
    if (lb) lb.onclick = async () => {
      lb.disabled = true;
      const r = await api("/api/claude-login", {}).catch(e => ({ ok: false, error: String(e) }));
      toast(r.ok ? "Окно входа открыто в виртуалке" : r.error);
      lb.disabled = false;
    };
    const cb = el.querySelector("[data-cont]");
    if (cb) cb.onclick = async () => {
      cb.disabled = true;
      const r = await api(`/api/chat/${c.id}/continue`, {});
      if (!r.ok) { toast(r.error); cb.disabled = false; return; }
      S = { settings: r.settings, projects: r.projects, chats: r.chats, limits: r.limits, local: r.local || S.local, engines: r.engines || S.engines, devices: r.devices || S.devices, grok: r.grok || S.grok, codex: r.codex || S.codex }; msgs = r.messages || [];
      renderConv(); renderTree(); poll();
    };
    const gb = el.querySelector("[data-grok-relogin]");
    if (gb) gb.onclick = () => cliLoginMenu("grok");
    const w = el.querySelector(".cc-work[data-c]");
    if (w) w.querySelector(".tog").onclick = () => { w.classList.toggle("open"); w.classList.contains("open") ? openWork.add(c.id) : openWork.delete(c.id); };
  }
  if (c && c.question) row.push(questionCard(c));
  else Q = null;
  const stay = new Set(row);
  [...box.childNodes].forEach(n => { if (!stay.has(n)) n.remove(); });
  row.forEach((el, i) => { if (box.childNodes[i] !== el) box.insertBefore(el, box.childNodes[i] || null); });
  box.scrollTop = stick ? box.scrollHeight : top;      // reading/watching above: don't yank to the bottom
}

/* ---------- Claude's questions (AskUserQuestion) ---------- */
let Q = null;      // {cid, qid, step, sel: [Set], other: [""], focus}
function questionCard(c) {
  const qs = c.question.questions;
  if (!Q || Q.cid !== c.id || Q.qid !== c.question.id) Q = { cid: c.id, qid: c.question.id, step: 0, sel: qs.map(() => new Set()), other: qs.map(() => ""), focus: 0 };
  const el = document.createElement("div");
  el.className = "cc-msg a"; el.id = "cc-q";
  drawQ(el, c);
  return el;
}
function drawQ(el, c) {
  el = el || document.getElementById("cc-q"); c = c || chatOf(Q.cid);
  if (!el || !c?.question) return;
  const qs = c.question.questions, q = qs[Q.step], sel = Q.sel[Q.step], n = q.options.length;
  const last = Q.step === qs.length - 1;
  el.innerHTML = `<div class="cc-q">
    <div class="qh">${q.header ? `<span class="chip">${esc(q.header)}</span>` : ""}${qs.length > 1 ? `<span class="steps">${qs.map((_, i) => `<i class="${i === Q.step ? "on" : i < Q.step ? "done" : ""}"></i>`).join("")}</span>` : ""}</div>
    <div class="qt">${esc(q.question)}${q.multi ? '<small>можно несколько</small>' : ""}</div>
    <div class="opts">${q.options.map((o, i) => `<button class="qo${sel.has(o.label) ? " on" : ""}${Q.focus === i ? " fo" : ""}${q.multi ? " multi" : ""}" data-i="${i}">
        <span class="k">${i + 1}</span><span class="tx"><b>${esc(o.label)}</b>${o.description ? `<small>${esc(o.description)}</small>` : ""}</span><span class="ck">${I.ok}</span></button>`).join("")}
      <label class="qo other${Q.other[Q.step] ? " on" : ""}${Q.focus === n ? " fo" : ""}" data-i="${n}"><span class="k">${n + 1}</span>
        <input type="text" spellcheck="false" placeholder="Другое — свой вариант" value="${esc(Q.other[Q.step])}"><span class="ck">${I.ok}</span></label></div>
    <div class="qf"><span class="hint">${n + 1 <= 9 ? `1–${n + 1}` : "↑↓"} выбрать · Enter ${last ? "ответить" : "дальше"}</span>
      ${Q.step ? '<button class="qb" data-a="back">Назад</button>' : ""}
      <button class="qgo" data-a="go"${answered(Q.step) ? "" : " disabled"}>${last ? "Ответить" : "Дальше"}</button></div></div>`;
  el.querySelectorAll(".qo:not(.other)").forEach(b => b.onclick = () => pickQ(+b.dataset.i));
  const inp = el.querySelector(".other input");
  inp.oninput = () => { Q.other[Q.step] = inp.value; if (!q.multi && inp.value.trim()) sel.clear();
    el.querySelectorAll(".qo:not(.other)").forEach((b, i) => b.classList.toggle("on", sel.has(q.options[i].label)));
    inp.closest(".qo").classList.toggle("on", !!inp.value.trim()); el.querySelector(".qgo").disabled = !answered(Q.step); };
  inp.onfocus = () => { Q.focus = n; el.querySelectorAll(".qo").forEach((b, i) => b.classList.toggle("fo", i === n)); };
  inp.onkeydown = (e) => { e.stopPropagation(); if (e.key === "Enter") { e.preventDefault(); nextQ(); } if (e.key === "Escape" || e.key === "ArrowUp") { inp.blur(); Q.focus = Math.max(0, n - (e.key === "ArrowUp" ? 1 : 0)); drawQ(); } };
  el.querySelector(".qgo").onclick = nextQ;
  const bk = el.querySelector(".qb"); if (bk) bk.onclick = () => { Q.step--; Q.focus = 0; drawQ(); };
}
function answered(step) { return Q.sel[step].size > 0 || !!Q.other[step].trim(); }
function pickQ(i) {
  const c = chatOf(Q.cid), q = c.question.questions[Q.step], sel = Q.sel[Q.step], n = q.options.length;
  Q.focus = i;
  if (i === n) { drawQ(); document.querySelector("#cc-q .other input")?.focus(); return; }
  const lb = q.options[i].label;
  if (q.multi) { sel.has(lb) ? sel.delete(lb) : sel.add(lb); drawQ(); return; }
  sel.clear(); sel.add(lb); Q.other[Q.step] = ""; drawQ();
  if (Q.step < c.question.questions.length - 1) setTimeout(() => { if (Q && answered(Q.step)) { Q.step++; Q.focus = 0; drawQ(); } }, 220);
}
async function nextQ() {
  const c = chatOf(Q.cid), qs = c.question.questions;
  if (!answered(Q.step)) return;
  if (Q.step < qs.length - 1) { Q.step++; Q.focus = 0; drawQ(); return; }
  const answers = qs.map((q, i) => {
    const picked = q.options.map(o => o.label).filter(l => Q.sel[i].has(l));
    if (Q.other[i].trim()) picked.push(Q.other[i].trim());
    return q.multi ? picked : (picked[picked.length - 1] || "");
  });
  const r = await api(`/api/chat/${c.id}/answer`, { answers });
  if (!r.ok) { toast(r.error); return; }
  Q = null; S = { settings: r.settings, projects: r.projects, chats: r.chats, limits: r.limits, local: r.local || S.local, engines: r.engines || S.engines, devices: r.devices || S.devices, grok: r.grok || S.grok, codex: r.codex || S.codex }; msgs = r.messages || [];
  renderConv(); renderTree(); renderOpts();
}
function qKey(e) {      // keyboard for the question card: 1–9, ↑↓, space (multi), Enter
  if (!Q || !document.getElementById("cc-q") || e.metaKey || e.ctrlKey || e.altKey) return false;
  const a = document.activeElement;
  if (a && a.tagName === "INPUT") return false;
  if (a && a.tagName === "TEXTAREA" && a.value.trim()) return false;
  const c = chatOf(Q.cid), q = c?.question?.questions[Q.step];
  if (!q) return false;
  const n = q.options.length;
  if (/^[1-9]$/.test(e.key) && +e.key <= n + 1) { pickQ(+e.key - 1); }
  else if (e.key === "ArrowDown" || e.key === "ArrowUp") { Q.focus = Math.max(0, Math.min(n, Q.focus + (e.key === "ArrowDown" ? 1 : -1))); drawQ(); if (Q.focus === n) document.querySelector("#cc-q .other input")?.focus(); }
  else if (e.key === " " && q.multi && Q.focus < n) { pickQ(Q.focus); }
  else if (e.key === "Enter") { if (!answered(Q.step) && Q.focus < n) pickQ(Q.focus); else nextQ(); }
  else return false;
  e.preventDefault(); e.stopPropagation();
  return true;
}

/* ---------- subscription limits: two thin lines pinned at the bottom of the side panel (5-hour session above, week below) ---------- */
function renderLimits() {
  const L = S.limits || {}, box = $("lim");
  if (["local", "grok", "codex"].includes(engineOf(cur && chatOf(cur)))) { box.classList.add("hidden"); return; }   // Claude plan limits mean nothing here
  const when = (t) => {
    if (!t) return "";
    const d = new Date(t * 1000), now = new Date(), hm = d.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
    const left = t * 1000 - now;
    if (left < 86400000 && d.getDate() === now.getDate()) return ` · сброс в ${hm}`;
    return ` · сброс ${d.toLocaleDateString("ru-RU", { weekday: "short", day: "numeric", month: "short" })}, ${hm}`;
  };
  let any = false;
  const gbs = (b) => (b / 2 ** 30).toFixed(b < 10 * 2 ** 30 ? 1 : 0).replace(".", ",") + " ГБ";
  // three bars (Dima, 2026-12-06): the server storage used, the 5-hour session, the week (a paired device: its own share)
  [["storage", "Сервер"], ["five_hour", "Сессия 5 ч"], ["seven_day", "Неделя"]].forEach(([k, name]) => {
    const ln = box.querySelector(`[data-k="${k}"]`), w = L[k];
    if (!ln) return;
    ln.classList.toggle("hidden", !w);
    if (!w) return;
    any = true;
    const p = Math.max(0, Math.min(100, w.pct));
    ln.querySelector("i").style.width = p + "%";
    ln.style.setProperty("--p", p + "%");
    const tip = k === "storage" ? `${gbs(w.used)} из ${gbs(w.quota)}`
      : w.share ? `${String(w.spent).replace(".", ",")}% из твоих ${w.share}%${when(w.resets)}`
      : `${Math.round(w.pct)}%${w.mine ? " — твои ходы" : ""}${when(w.resets)}`;
    const planTip = w.mine && w.plan != null ? ` · вся подписка ${Math.round(w.plan)}% (с устройствами и Claude вне VG)` : "";
    ln.querySelector(".tip").textContent = tip;   // the label already names it
    ln.title = `${name}: ${tip}${planTip}`;
  });
  box.classList.toggle("hidden", !any);
}

/* live refresh while something runs */
let pollT = null, lastSig = "", lastTree = "";
/* what the list on the left shows: it is drawn again only when this changes */
const treeSig = () => JSON.stringify([cur, S.settings.project, S.settings.engine, S.projects, S.chats.map(c => [c.id, c.title, c.project, !!c.archived, c.parent, c.engine, c.device, c.cwd, ACTIVE(c) ? Math.round(c.run.pct) : -1])]);
function poll() {
  clearTimeout(pollT);
  if (VG.mode !== "cc") return;
  const busy = S.chats.some(c => c.status === "running" || c.status === "question" || (c.status === "waiting_backend" && !c.archived))
    || ((S.local || {}).models || []).some(m => m.downloading) || ["starting", "ready"].includes(((S.local || {}).server || {}).state);
  pollT = setTimeout(async () => {
    try {
      const r = await api("/api/state");
      if (r.ok) {
        const sig = JSON.stringify([r.limits, r.local, r.projects.length, r.chats.map(c => [c.id, c.title, c.archived, c.updated, c.status, c.run, !!c.question, c.rules, c.folds, c.notes, c.plan, c.ctx])]);
        if (sig !== lastSig) {
          const was = cur && chatOf(cur);
          lastSig = sig; S = { settings: r.settings, projects: r.projects, chats: r.chats, limits: r.limits, local: r.local || S.local, engines: r.engines || S.engines, devices: r.devices || S.devices, grok: r.grok || S.grok, codex: r.codex || S.codex };
          const now = cur && chatOf(cur);
          if (now && (!was || was.status !== now.status || (was.updated || 0) !== (now.updated || 0)
              || was.app_rev !== now.app_rev || JSON.stringify([was.rules, was.folds, was.notes]) !== JSON.stringify([now.rules, now.folds, now.notes]))) {   // notes (rules / folded) too   // a reply may have landed
            const rc = await api(`/api/chat/${cur}`); if (rc.ok && cur === rc.chat.id) msgs = rc.messages || [];
          }
          const ts = treeSig();
          if (ts !== lastTree && !edit) { lastTree = ts; renderTree(); }
          renderOpts(); if (cur && !Q) renderConv();
        }
      }
    } catch {}
    poll();
  }, busy ? 2500 : 8000);
}
function setChatLayout(on, animate) {
  const main = $("main"), dock = $("dock");
  if (main.classList.contains("chat") === on) return;
  const before = dock.getBoundingClientRect().top;
  main.classList.toggle("chat", on);
  if (!animate) return;
  const d = before - dock.getBoundingClientRect().top;
  dock.style.transition = "none"; dock.style.transform = `translateY(${d}px)`;
  dock.getBoundingClientRect();
  dock.style.transition = "transform .75s cubic-bezier(.16,1,.3,1)"; dock.style.transform = "";
  const conv = $("conv");
  conv.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 420, delay: 260, easing: "ease", fill: "backwards" });
}
async function openChat(id) {
  const r = await api(`/api/chat/${id}`);
  if (!r.ok) { toast(r.error); return; }
  cur = id; msgs = r.messages || [];
  VG.panes?.ccChat(id);
  const i = S.chats.findIndex(c => c.id === id); if (i >= 0) S.chats[i] = r.chat;
  files = []; renderChips();
  setChatLayout(true, false);
  renderConv(); renderTree(); renderOpts();
  $("text").focus();
}
function newChat(project) {
  cur = null; subOf = null; msgs = []; files = []; renderChips();
  VG.panes?.ccChat("");
  if (project) api("/api/settings", { project }).then(apply);
  setChatLayout(false, true);
  $("conv").innerHTML = "";
  renderTree(); renderOpts();
  setTimeout(() => $("text").focus(), 60);
}

/* ---------- input ---------- */
function autosize() { const t = $("text"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 180) + "px"; t.classList.toggle("scroll", t.scrollHeight > 182); ibarUpd(); }
function renderChips() {
  $("chips").innerHTML = files.map((f, i) => `<span class="cc-chip${/\.(png|jpe?g|webp|gif)$/i.test(f) ? " pic" : ""}" title="${esc(f)}">${/\.(png|jpe?g|webp|gif)$/i.test(f) ? `<img alt="" src="/cc/api/media?path=${encodeURIComponent(f)}">` : I.file}<span>${esc(base(f))}</span><button data-i="${i}" title="Убрать">${I.del}</button></span>`).join("");
  $("form").classList.toggle("has-files", files.length > 0);
}
async function attach() {
  if (!window.pywebview?.api?.pick_any) { toast("Выбор файлов работает в приложении"); return; }
  const st = S.settings, c = cur && chatOf(cur);
  const got = await window.pywebview.api.pick_any((c && c.cwd) || st.cwd || null);
  (got || []).forEach(f => { if (!files.includes(f)) files.push(f); });
  renderChips(); $("text").focus();
}
/* the bridge (app/bridge.py): the first message to Claude on the server asks once whether it may work on this computer —
   off by default and hidden in Settings, a guest never found it (Dima, 2026-12-08) */
let bridgeAsked = false;
async function askBridge(st) {
  if (bridgeAsked) return;
  const c = cur && chatOf(cur);
  if ((c ? engineOf(c) : st.engine || "claude") !== "claude") return;
  const hb = VG.hub?.d?.connected !== undefined ? VG.hub.d : await VG.api("/api/hub").catch(() => ({})), guest = hb.connected && hb.claude !== false;
  const server = c ? ["pc", "hub"].includes(c.device) : !!(guest || (S.devices?.route || {}).cc === "pc");
  if (!server) return;
  const br = await VG.api("/api/bridge").catch(() => null);
  bridgeAsked = true;
  if (!br || !br.ok || br.on || br.asked) return;
  const yes = confirm("Разрешить Claude работать на этом компьютере?\n\nClaude думает на сервере. Если разрешить, он сможет смотреть и менять файлы здесь (рабочий стол, загрузки, проекты) и запускать команды, как ты сам. Каждое его действие видно в чате.\n\nБез этого он видит только сервер. Поменять можно в Настройки → Сервер.");
  await VG.api("/api/bridge", { on: yes }).catch(() => null);
  toast(yes ? "Готово: Claude работает на этом компьютере" : "Хорошо: Claude видит только сервер");
}
/* what was being typed survives a restart (an update may come in the middle) */
{
  let t = 0;
  $("text").addEventListener("input", () => { clearTimeout(t); t = setTimeout(() => { const v = $("text").value; v.trim() ? localStorage.setItem("cc.draft", JSON.stringify({ v, t: Date.now() })) : localStorage.removeItem("cc.draft"); }, 400); });
  try { const d = JSON.parse(localStorage.getItem("cc.draft") || "null"); if (d && Date.now() - d.t < 864e5 && !$("text").value) { $("text").value = d.v; setTimeout(autosize, 0); } } catch {}
}
async function submit(e) {
  if (e) e.preventDefault();
  const text = $("text").value.trim();
  if ((!text && !files.length) || sending) return;
  sending = true;
  const first = !cur;
  try {
    const st = S.settings;
    await askBridge(st);
    const loc = engineOf(cur && chatOf(cur)) === "local";
    const r = await api("/api/send", { chat: cur, parent: cur ? null : subOf, text, files, project: st.project, cwd: st.cwd, engine: st.engine || "claude",
      model: loc ? st.local_model : st.model, effort: loc ? st.local_effort : st.effort,
      reply: cur && reply ? { id: reply.id, quote: reply.quote || null } : null });
    if (!r.ok) { toast(r.error); return; }
    $("text").value = ""; files = []; renderChips(); autosize(); setReply(null);
    localStorage.removeItem("cc.draft");
    S = { settings: r.settings, projects: r.projects, chats: r.chats, limits: r.limits, local: r.local || S.local, engines: r.engines || S.engines, devices: r.devices || S.devices, grok: r.grok || S.grok, codex: r.codex || S.codex };
    cur = r.chat.id; msgs = r.messages || [];
    if (first) setChatLayout(true, true);
    renderConv(); renderTree(); renderOpts(); poll();
  } catch (err) { toast("Ошибка: " + err); }
  finally { sending = false; }
}
/* voice: the same dictation as VE (local recording + transcription) */
const veApi = (p, b) => VG.api("/ve" + p, b);
async function micClick() {
  const b = $("mic");
  if (b.classList.contains("busy")) return;
  if (!rec) {
    const r = await VG.voice.start();
    if (!r.ok) { toast(r.error); return; }
    rec = { t0: Date.now(), timer: setInterval(() => { $("recTime").textContent = VG.fmtClock((Date.now() - rec.t0) / 1000); }, 250) };
    $("recTime").textContent = "0:00"; b.classList.add("rec"); b.title = "Остановить запись";
    return;
  }
  clearInterval(rec.timer); rec = null;
  b.classList.remove("rec"); b.classList.add("busy"); b.title = "Расшифровываю…";
  try {
    const r = await VG.voice.stop();
    if (!r.ok) { toast(r.error); return; }
    const t = $("text"), c0 = t.value.trim();
    t.value = (c0 ? c0 + " " : "") + (r.text || ""); autosize(); t.focus();
  } finally { b.classList.remove("busy"); b.title = "Наговорить голосом"; }
}
function cancelRec() { if (!rec) return; clearInterval(rec.timer); rec = null; $("mic").classList.remove("rec"); VG.voice.cancel(); }

let pickedDefault = false;
async function load() {
  try {
    const r = await api("/api/state");
    if (r && r.model_list) setModels(r.model_list);
    apply(r);
    if (!pickedDefault && r && r.ok) {   // after a start: the first ready AI by priority (Settings → Персонализация)
      pickedDefault = true;
      const first = (r.engines || []).filter(e => e.key !== "img" && e.ready)
        .sort((a, b) => VG.prefs.rank("ai", a.key) - VG.prefs.rank("ai", b.key))[0];
      if (first && first.key !== r.settings.engine) apply(await api("/api/settings", { engine: first.key }));
    }
  } catch {}
}
VG.ccDefault = () => { pickedDefault = false; return load(); };


/* ---------- Скиллы: Claude Code skills in Windows (user · app · plugin) + project skills on the Mac ---------- */
const SRC = { user: "свой", project: "проект", app: "приложение Claude", plugin: "плагин", lai: "Local AI", claude: "Claude Code · только чтение" };
const SRC_H = { user: "Мои скиллы", project: "Скиллы проектов", app: "Из приложения Claude", plugin: "Плагины", lai: "Скиллы Local AI", claude: "Из Claude Code — только чтение" };
let SK = { items: [] }, skSel = null, skLai = false, skTab = "skills";
const skBase = () => skLai ? "/api/lai" : "/api";   // the same sheet serves CC (Windows) and LAI (Mac folder)
const skRO = (x) => x.source === "app" || x.source === "plugin" || x.source === "claude";
const skM = () => document.getElementById("cc-skills");
function skState(r, busy) {
  const el = $("skState");
  if (busy) { el.textContent = busy; el.className = "cc-skst"; return; }
  const t = r.ts ? new Date(r.ts * 1000).toLocaleString("ru-RU", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";
  el.textContent = r.error ? `${r.error}${t ? " · список от " + t : ""}` : (t ? (r.cached ? "из кеша · " : "обновлено · ") + t : "");
  el.className = "cc-skst" + (r.error ? " bad" : "");
}
function renderSkills() {
  const L = $("skList");
  if (!SK.items.length) {
    L.innerHTML = skLai ? '<div class="empty">Своих скиллов у Local AI пока нет — загрузи папку со SKILL.md. Скиллы Claude Code появятся здесь после «Обновить» в CC.</div>'
      : '<div class="empty">Скиллов пока нет в списке. Включи Windows и нажми «Обновить».</div>';
    return;
  }
  let html = "", last = null;
  SK.items.forEach((x, i) => {
    if (x.source !== last) { html += `<div class="gh">${SRC_H[x.source] || x.source}</div>`; last = x.source; }
    html += `<button class="sk${skSel === x.path ? " on" : ""}" data-i="${i}"><b>${esc(x.name)}${x.project ? `<i>${esc(x.project)}</i>` : ""}</b>`
      + `<small>${esc(x.description || "без описания")}</small></button>`;
  });
  L.innerHTML = html;
}
async function showSkill(x) {
  skSel = x.path; renderSkills();
  $("skHead").textContent = `${SRC[x.source] || x.source} · ${x.path}`;
  $("skText").textContent = "…";
  const r = await api(skBase() + "/skill?path=" + encodeURIComponent(x.path));
  if (skSel === x.path) $("skText").textContent = r && r.ok ? r.skill.text : (r && r.error) || "Не прочитал";
}
async function loadSkills(refresh) {
  if (refresh && !skLai) skState({}, "читаю скиллы в Windows…");
  const r = await api(skBase() + "/skills" + (refresh && !skLai ? "?refresh=1" : ""));
  if (!r || !r.ok) return;
  SK = r; skLai ? skStateLai() : skState(r); renderSkills();
  const x = SK.items.find(i => i.path === skSel) || SK.items[0];
  if (x && skSel !== x.path) showSkill(x);
  if (!x) { $("skHead").textContent = ""; $("skText").textContent = ""; }
}
function skStateLai() {
  const own = SK.items.filter(x => x.source === "lai").length, cl = SK.items.length - own;
  $("skState").className = "cc-skst";
  $("skState").textContent = `${own} своих${cl ? ` · ${cl} из Claude Code` : ""}`;
}
function openSkills() {
  const lai = engNow() === "local";
  if (lai !== skLai) { SK = { items: [] }; skSel = null; $("skHead").textContent = ""; $("skText").textContent = ""; renderSkills(); }
  skLai = lai;
  $("skTitle").textContent = lai ? "Local AI" : "Скиллы";
  $("skTabs").classList.toggle("hidden", !lai);
  $("skRefresh").title = lai ? "Перечитать папку скиллов" : "Перечитать из Windows";
  skM().classList.remove("hidden");
  skTabSet(lai ? skTab : "skills");
  if (lai) loadSkills(false); else loadSkills(false).then(() => loadSkills(true));
}
/* LAI: Скиллы · Персонализация · Память */
function skTabSet(t) {
  skTab = t;
  document.querySelectorAll("#cc-skTabs button").forEach(b => b.classList.toggle("on", b.dataset.t === t));
  skM().querySelector(".cc-skb").classList.toggle("hidden", t !== "skills");
  $("skPersona").classList.toggle("hidden", t !== "persona");
  $("skMemory").classList.toggle("hidden", t !== "memory");
  $("skRefresh").classList.toggle("hidden", t !== "skills");
  $("skUp").classList.toggle("hidden", t !== "skills");
  if (t === "skills") { if (skLai) skStateLai(); }
  else $("skState").textContent = "";
  if (t === "persona") loadPersona();
  if (t === "memory") loadMemory();
}
async function loadPersona() {
  const r = await api("/api/lai/persona"); if (!r || !r.ok) return;
  $("psAbout").value = r.persona.about || ""; $("psStyle").value = r.persona.style || "";
  $("psNote").textContent = "Добавляется к каждому разговору Local AI";
}
async function savePersona() {
  const r = await api("/api/lai/persona", { about: $("psAbout").value, style: $("psStyle").value });
  if (!r || !r.ok) { toast((r && r.error) || "Не сохранил"); return; }
  $("psNote").textContent = "Сохранено — действует со следующего ответа"; toast("Персонализация сохранена");
}
let MM = [];
function renderMemory() {
  const L = $("mmList");
  if (!MM.length) { L.innerHTML = '<div class="empty">Пока ничего не запомнено. Скажи в чате Local AI «запомни, что…» или добавь факт сверху.</div>'; return; }
  L.innerHTML = MM.map((f, i) => `<div class="mm" data-i="${i}"><span class="tx">${esc(f.text)}</span>`
    + `<small>${f.ts ? new Date(f.ts * 1000).toLocaleDateString("ru-RU", { day: "numeric", month: "short" }) : ""}</small>`
    + `<button class="mmx" data-i="${i}" title="Забыть" aria-label="Забыть">×</button></div>`).join("");
}
async function loadMemory(body) {
  const r = await api("/api/lai/memory", body);
  if (!r || !r.ok) { toast((r && r.error) || "Не получилось"); return false; }
  MM = r.facts || []; renderMemory();
  $("skState").className = "cc-skst"; $("skState").textContent = MM.length ? `${MM.length} фактов` : "";
  return true;
}
async function addFact() {
  const v = $("mmNew").value.trim(); if (!v) return;
  if (await loadMemory({ add: v })) $("mmNew").value = "";
}
function editFact(i) {
  const f = MM[i], row = $("mmList").querySelector(`.mm[data-i="${i}"]`); if (!f || !row) return;
  const tx = row.querySelector(".tx");
  tx.innerHTML = `<input maxlength="300" value="${esc(f.text)}">`;
  const inp = tx.querySelector("input"); inp.focus(); inp.select();
  let done = false;
  const fin = (ok) => { if (done) return; done = true; const v = inp.value.trim(); if (ok && v && v !== f.text) loadMemory({ edit: f.id, text: v }); else renderMemory(); };
  inp.onkeydown = (e) => { if (e.key === "Enter") fin(true); if (e.key === "Escape") fin(false); };
  inp.onblur = () => fin(true);
}
function closeSkills() { skM().classList.add("hidden"); closeMenu(); }
async function delSkill(x) {
  if (x.source === "claude") { toast("Это скилл Claude Code — Local AI его только читает. Удалять — в режиме CC"); return; }
  if (x.source === "app" || x.source === "plugin") { toast("Этот скилл ставит приложение Claude или плагин — удаляй его там"); return; }
  if (!confirm(`Удалить скилл «${x.name}»?\n\n${x.source === "lai" ? "Папка скилла удалится из скиллов Local AI на Mac." : x.source === "project" ? "Папка скилла в проекте удалится с диска." : "Папка скилла удалится из Claude Code в Windows."}`)) return;
  skState({}, "удаляю…");
  const r = await api(skBase() + "/skills/delete", { path: x.path });
  if (!r || !r.ok) { skState(SK); toast((r && r.error) || "Не удалил"); return; }
  if (skSel === x.path) skSel = null;
  SK = r; skLai ? skStateLai() : skState(r); renderSkills(); toast(`Скилл «${x.name}» удалён`);
  const y = SK.items[0]; if (y && !skSel) showSkill(y);
}
async function uploadSkill(path, replace = false) {
  skState({}, skLai ? "загружаю…" : "загружаю в Windows…");
  const r = await api(skBase() + "/skills/upload", { path, replace });
  if (r && r.exists) {
    skState(SK);
    if (confirm(`Скилл «${r.name}» уже есть. Заменить его новой версией?`)) return uploadSkill(path, true);
    return;
  }
  if (!r || !r.ok) { skState(SK); toast((r && r.error) || "Не загрузил"); return; }
  SK = r; skLai ? skStateLai() : skState(r); toast(`Скилл «${r.name}» установлен`);
  const x = SK.items.find(i => (i.source === "user" || i.source === "lai") && i.name === r.name); if (x) showSkill(x); else renderSkills();
}
function skUpMenu() {
  openMenu($("skUp"), '<button class="mi" data-v="dir"><span class="tx">Папка скилла…</span></button>'
    + '<button class="mi" data-v="file"><span class="tx">ZIP или SKILL.md…</span></button>', async (v) => {
    if (!window.pywebview) return;
    const p = v === "dir" ? await window.pywebview.api.pick_folder(null) : await window.pywebview.api.pick_skill_file();
    if (p) uploadSkill(p);
  });
}
function initSkills() {
  document.body.appendChild($("menu"));   // above the Скиллы sheet too
  document.getElementById("ccSkillsBtn").onclick = openSkills;
  $("skClose").onclick = closeSkills;
  $("skRefresh").onclick = () => loadSkills(true);
  $("skUp").onclick = skUpMenu;
  $("skTabs").onclick = (e) => { const b = e.target.closest("button[data-t]"); if (b) skTabSet(b.dataset.t); };
  $("psSave").onclick = savePersona;
  $("mmAdd").onclick = addFact;
  $("mmNew").onkeydown = (e) => { if (e.key === "Enter") addFact(); };
  const M = $("mmList");
  M.onclick = (e) => { const x = e.target.closest(".mmx"); if (x) { const f = MM[+x.dataset.i]; if (f) loadMemory({ delete: f.id }); } };
  M.ondblclick = (e) => { const r = e.target.closest(".mm"); if (r && !e.target.closest(".mmx")) editFact(+r.dataset.i); };
  skM().addEventListener("click", (e) => { if (e.target === skM()) closeSkills(); });
  const L = $("skList");
  L.onclick = (e) => { const b = e.target.closest(".sk"); if (b) showSkill(SK.items[+b.dataset.i]); };
  L.oncontextmenu = (e) => {
    const b = e.target.closest(".sk"); if (!b) return;
    e.preventDefault();
    const x = SK.items[+b.dataset.i], ro = skRO(x);
    ctx(b, e, item("show", "show", "Показать SKILL.md") + '<div class="sep"></div>'
      + item("del", "del", x.source === "claude" ? "Только чтение" : ro ? "Удалить (в приложении)" : "Удалить", "danger"), (v) => { if (v === "show") showSkill(x); else delSkill(x); });
  };
}
function init() {
  initSkills(); initRules();
  $("form").addEventListener("submit", submit);
  $("text").addEventListener("input", autosize);
  VG.bindImagePaste($("text"), (paths) => VG.modes.cc.onDrop(paths));
  $("text").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); } });
  ibarUpd = VG.ibar($("form"), $("text"));
  $("plus").onclick = attach;
  $("mic").onclick = micClick;
  $("chips").onclick = (e) => { const b = e.target.closest("[data-i]"); if (b) { files.splice(+b.dataset.i, 1); renderChips(); } };
  $("new").onclick = () => newChat();
  $("addProj").onclick = () => { edit = { kind: "proj", parent: null }; renderTree(); };
  $("addFolder").onclick = addFolder;
  $("archBtn").onclick = () => setArchView(true);
  $("projFold").onclick = () => { fold.proj = !fold.proj; saveFold(); renderTree(); };
  $("archBack").onclick = () => setArchView(false);
  $("folder").onclick = folderMenu;
  $("dev").onclick = devMenu;
  $("model").onclick = modelMenu;
  VG.group("ai", { tab: document.getElementById("aiTab"), sub: document.getElementById("aisub"), items: engineItems, pick: selectEngine });
  $("effort").onclick = effortMenu;
  $("sig").innerHTML = SIG_SVG;
  $("sig").onclick = (e) => { e.stopPropagation(); sigPop(); };
  document.addEventListener("pointerdown", (e) => {
    if (!e.target.closest("#cc-sigPop, #cc-sig")) $("sigPop").classList.add("hidden");
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" || e.ctrlKey || e.metaKey) $("sigPop").classList.add("hidden"); });
  addEventListener("resize", () => { if (!$("sigPop").classList.contains("hidden")) sigPop(true); });
  document.addEventListener("mousedown", (e) => { if (menuFor && !e.target.closest("#cc-menu") && !e.target.closest(".cc-opt") && e.button === 0) closeMenu(); });
  $("panel").addEventListener("contextmenu", (e) => e.preventDefault());   // no browser menu in the panel
  document.addEventListener("selectionchange", () => { clearTimeout(selPop._t); selPop._t = setTimeout(() => VG.mode === "cc" && selPop(), 180); });
  $("conv").addEventListener("scroll", () => document.getElementById("cc-selpop")?.classList.add("hidden"), { passive: true });
  window.addEventListener("resize", closeMenu);
  load();
}
async function onKey(e) {
  if (!skM().classList.contains("hidden")) { if (e.key === "Escape") { e.preventDefault(); closeSkills(); } return; }
  if (e.key === "Escape" && rec) { cancelRec(); return; }
  if (qKey(e)) return;
  const t = $("text");
  if (e.metaKey && document.activeElement === t && window.pywebview) {
    if (e.key === "v" || e.key === "м") {
      e.preventDefault();
      VG.pasteInto(t, (paths) => VG.modes.cc.onDrop(paths), autosize);   // a copied image / Finder files -> attachments
    } else if (e.key === "a" || e.key === "ф") { e.preventDefault(); t.select(); }
    return;
  }
  if (e.metaKey && (e.key === "n" || e.key === "т")) { e.preventDefault(); newChat(); return; }
  const tag = document.activeElement?.tagName;
  if (document.activeElement !== t && tag !== "INPUT" && tag !== "TEXTAREA" &&!e.metaKey && !e.ctrlKey && e.key.length === 1
      && document.getElementById("settings").classList.contains("hidden")) t.focus();
}

VG.modes.cc = {
  init, onKey, togglePanel, setPanel, openSkills, tabClick,
  reload() { load(); },                         // engines turned on/off in the gear
  renderHistory(box) { box.innerHTML = ""; },
  // the re-render waits for the slide-in (2026-12-07 lag fix): rebuilding the chat during the animation dropped frames
  onShow() { VG.panes?.onCc(true); setPanel(false); if (archView) setArchView(false); clearTimeout(this._ld); this._ld = setTimeout(() => VG.mode === "cc" && load().then(poll), 320); setTimeout(() => $("text").focus(), 120); },   // the panel starts hidden each time
  current: () => cur,
  onHide() { VG.panes?.onCc(false); closeMenu(); clearTimeout(pollT); document.body.classList.remove("cc-panel-open"); document.getElementById("cc-selpop")?.classList.add("hidden"); },
  onEscape() {
    if (menuFor) { closeMenu(); return true; }
    if (editing) { editing = null; renderConv(); return true; }
    if (reply) { setReply(null); return true; }
    return false;
  },
  acceptsImages: true,                          // images dragged from Safari / pasted -> saved by /api/drop -> attachments
  onDrop(paths) { (paths || []).forEach(f => { if (!files.includes(f)) files.push(f); }); renderChips(); },
};
})();
