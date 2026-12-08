/* VE — video editing pipeline: link + words (or voice) -> download -> sync -> cut, several projects in parallel */
(() => {
const $ = (id) => document.getElementById("ve-" + id);
const G = (id) => document.getElementById(id);
const api = (p, b) => VG.api("/ve" + p, b);
const { esc, toast } = VG;
const STAGES = [["download", "Загрузка"], ["sync", "Синхронизация и транскрибация"], ["cut", "Нарезка"]];
const TYPE = { podcast: "подкаст", talking_head: "говорящая голова" };
const I = {
  pause: '<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6.5" y="5" width="3.6" height="14" rx="1.2"/><rect x="13.9" y="5" width="3.6" height="14" rx="1.2"/></svg>',
  play: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5.6v12.8a1 1 0 0 0 1.5.86l10.2-6.4a1 1 0 0 0 0-1.72L9.5 4.74A1 1 0 0 0 8 5.6z"/></svg>',
  reset: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/></svg>',
  folder: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2.2h7a2 2 0 0 1 2 2v7.8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/></svg>',
  chev: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9.5l6 6 6-6"/></svg>',
  ok: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
};
let state = { jobs: [], base: {}, codex: {}, prompt: {}, mic: false };
let pollT = 0, rec = null, submitting = false;
const cards = new Map();
const expanded = new Set();
const pending = new Set();    // just-submitted jobs still being parsed: spinner on the send button instead of a card

/* FLIP: blocks (input + list) glide to their new place instead of jumping when the layout changes */
function flip(change) {
  const els = [G("ve-head"), G("ve-cards")].filter(Boolean);
  const before = els.map(e => e.getBoundingClientRect().top);
  change();
  els.forEach((e, i) => {
    const d = before[i] - e.getBoundingClientRect().top;
    if (Math.abs(d) < 1) return;
    e.style.transition = "none"; e.style.transform = `translateY(${d}px)`;
    e.getBoundingClientRect();
    e.style.transition = "transform .55s cubic-bezier(.16,1,.3,1)"; e.style.transform = "";
  });
}
let spinTimer = null;
function spin(on) {
  clearTimeout(spinTimer);
  if (on) spinTimer = setTimeout(() => $("send").classList.add("loading"), 220);   // instant parses never show it
  else $("send").classList.remove("loading");
}   // cards the user opened (kept for this session)

function fmtEta(s) {
  if (s == null || !isFinite(s)) return "";
  s = Math.max(1, Math.round(s));
  const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), ss = s % 60;
  if (h) return `${h} ч ${String(m).padStart(2, "0")} мин`;
  if (m) return `${m} мин ${String(ss).padStart(2, "0")} с`;
  return `${ss} с`;
}
const WIN = /Windows/i.test(navigator.userAgent);
const short = (p) => String(p || "").replace(/^\/Users\/[^/]+/, "~").replace(/^[A-Za-z]:\\Users\\[^\\]+/, "~");

/* ---------- input ---------- */
let ibarUpd = () => {};
function autosize() { const t = $("text"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 118) + "px"; ibarUpd(); }
let msgT = 0;
function setMsg(text, kind) {
  clearTimeout(msgT);
  flip(() => { $("msg").textContent = text || ""; $("msg").className = "msg" + (kind ? " " + kind : ""); });
  if (text && kind === "soft") msgT = setTimeout(() => setMsg(""), 7000);   // hints go away, errors stay
}
async function submit(e) {
  if (e) e.preventDefault();
  const text = $("text").value.trim();
  const inputs = VG.veTasks.inputs();
  if ((!text && !inputs.length) || submitting) return;
  submitting = true; $("send").disabled = true;
  try {
    spin(true);
    const r = await api("/api/submit", { text, inputs });
    if (!r.ok) { spin(false); setMsg(r.error, "err"); return; }
    if (r.task) {                                   // «Задача»: plan card instead of the podcast pipeline
      spin(false); VG.veTasks.clearInputs(); $("text").value = ""; autosize(); setMsg("");
      await refresh(); return;
    }
    if (r.job?.state === "parsing") { pending.add(r.job.id); fastPoll(); } else spin(false);
    $("text").value = ""; autosize();
    setMsg(r.heuristic ? `ИИ сейчас недоступен (${WIN ? "Codex" : "Windows/VPN"}): разобрал фразу сам.` : "", r.heuristic ? "soft" : "");
    await refresh();
  } catch (err) { setMsg("Ошибка: " + err, "err"); }
  finally { submitting = false; $("send").disabled = false; }
}

function fastPoll() {
  const tick = async () => { await refresh(); if (pending.size) setTimeout(tick, 300); };
  setTimeout(tick, 100);
}

/* ---------- voice ---------- */
async function micClick() {
  const b = $("mic");
  if (b.classList.contains("busy")) return;
  if (!rec) {
    const r = await api("/api/mic/start", { web: !!navigator.mediaDevices?.getUserMedia && !!window.MediaRecorder });
    if (!r.ok) { toast(r.error); return; }
    let web = null;
    if (r.web) {                       // Windows: the window records itself (WebView2), the backend only transcribes
      try { web = await webRecStart(); }
      catch (err) { toast("Нет доступа к микрофону: Параметры → Конфиденциальность → Микрофон"); return; }
    }
    rec = { web, t0: Date.now(), timer: setInterval(() => { G("ve-recTime").textContent = VG.fmtClock((Date.now() - rec.t0) / 1000); }, 250) };
    G("ve-recTime").textContent = "0:00";
    b.classList.add("rec"); b.title = "Остановить запись";
    return;
  }
  const web = rec.web;
  clearInterval(rec.timer); rec = null;
  b.classList.remove("rec"); b.classList.add("busy"); b.title = "Расшифровываю…";
  try {
    let r;
    if (web) {
      const blob = await webRecStop(web);
      r = await fetch("/ve/api/mic/upload", { method: "POST", headers: { "Content-Type": blob.type || "audio/webm" }, body: blob }).then(x => x.json());
    } else r = await api("/api/mic/stop", {});
    if (!r.ok) { toast(r.error); return; }
    const t = $("text"), cur = t.value.trim();
    t.value = (cur ? cur + " " : "") + (r.text || ""); autosize(); t.focus();
    t.selectionStart = t.selectionEnd = t.value.length;
  } finally { b.classList.remove("busy"); b.title = "Наговорить голосом"; }
}
function cancelRec() {
  if (!rec) return;
  clearInterval(rec.timer);
  if (rec.web) webRecStop(rec.web).catch(() => {});
  rec = null; $("mic").classList.remove("rec"); api("/api/mic/cancel", {});
}
async function webRecStart() {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
  const type = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus"].find(t => window.MediaRecorder?.isTypeSupported?.(t)) || "";
  const mr = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
  const chunks = [];
  mr.ondataavailable = (e) => { if (e.data && e.data.size) chunks.push(e.data); };
  mr.start(250);
  return { mr, stream, chunks };
}
function webRecStop(w) {
  return new Promise((res) => {
    const done = () => { w.stream.getTracks().forEach(t => t.stop()); res(new Blob(w.chunks, { type: w.mr.mimeType || "audio/webm" })); };
    if (w.mr.state === "inactive") return done();
    w.mr.onstop = done; w.mr.stop();
  });
}

/* ---------- cards ---------- */
function cardSkeleton(j) {
  const el = document.createElement("div");
  el.className = "vcard enter" + (expanded.has(j.id) ? " open" : ""); el.dataset.id = j.id;
  el.innerHTML = `
    <div class="vtop">
      <div class="vtt"><div class="vtitle"><b class="vname"></b><span class="vtag dim vfb hidden">в «Загрузках»</span></div></div>
      <div class="vsum"><div class="bar"><i></i></div><span class="vpct">0%</span></div>
      <button class="vwhere hidden" title="Где Claude Code режет этот проект — только для него"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3.5" y="5" width="17" height="11" rx="2"/><path d="M9 19.5h6M12 16v3.5"/></svg><span></span></button>
      <div class="vctl">
        <button class="ib vfolder" title="Открыть папку">${I.folder}</button>
        <button class="ib vpause" title="Пауза">${I.pause}</button>
        <button class="ib varrow" title="Подробнее">${I.chev}</button>
        <button class="ib danger vreset" title="Сбросить проект: остановить и удалить папку">${I.reset}</button>
      </div>
    </div>
    <div class="vfold vmore"><div class="vfold-in">
      <div class="vpath"></div>
      <div class="vstages"></div>
      <div class="vnote"></div>
      <div class="vacts"></div>
    </div></div>`;
  const toggle = () => {
    const open = !el.classList.contains("open");
    el.classList.toggle("open", open);
    if (open) expanded.add(j.id); else expanded.delete(j.id);
    el.querySelector(".varrow").title = open ? "Свернуть" : "Подробнее";
  };
  el.querySelector(".varrow").onclick = toggle;
  el.querySelector(".vtt").onclick = toggle;
  el.querySelector(".vsum").onclick = toggle;
  el.querySelector(".vfolder").onclick = () => act(j.id, "open");
  el.querySelector(".vwhere").onclick = (e) => { e.stopPropagation(); whereMenu(el, cards.get(j.id)?.job || j); };
  el.querySelector(".vpause").onclick = () => act(j.id, el.classList.contains("paused") ? "resume" : "pause");
  el.querySelector(".vreset").onclick = () => {
    const c = cards.get(j.id)?.job;
    const name = c?.title || "этот проект";
    if (!confirm(`Сбросить «${name}»?\n\nОстановлю загрузку и обработку и удалю папку проекта вместе со всеми исходниками.`)) return;
    flip(() => { el.classList.add("leaving"); });
    act(j.id, "reset");
    setTimeout(() => { flip(() => { el.remove(); cards.delete(j.id); expanded.delete(j.id); layout(); }); }, 320);
  };
  el.querySelector(".vpath").onclick = () => { const c = cards.get(j.id)?.job; if (c?.dir) api("/api/open-path", { path: c.dir }); };
  requestAnimationFrame(() => requestAnimationFrame(() => el.classList.remove("enter")));
  return el;
}
/* Per-project «where Claude Code cuts» (Dima, 2026-12-07): the PC is away for hours -> move just this project to the
   Mac (or back) without touching the setting or restarting it; a waiting cut picks the new place up at once. */
function whereMenu(el, j) {
  document.querySelector(".vwmenu")?.remove();
  const ws = (j.wheres || []).filter(x => x.key !== "auto");
  const defLabel = ((j.wheres || []).find(x => x.key === j.where_def) || {}).label || "Авто";
  const items = [{ key: "default", label: `Как в настройках · ${defLabel}`, on: !j.cut_where },
                 ...((j.where_def !== "auto") ? [{ key: "auto", label: "Авто: комп, если свободен", on: j.cut_where === "auto" }] : []),
                 ...ws.map(x => ({ key: x.key, label: x.label, on: j.cut_where === x.key }))];
  const m = document.createElement("div");
  m.className = "vwmenu";
  m.innerHTML = `<small>Где режет Claude Code · только этот проект</small>` + items.map(x =>
    `<button data-w="${esc(x.key)}" class="${x.on ? "on" : ""}">${esc(x.label)}${x.on ? " ✓" : ""}</button>`).join("");
  document.body.appendChild(m);
  const r = el.querySelector(".vwhere").getBoundingClientRect();
  m.style.top = (r.bottom + 6) + "px";
  m.style.left = Math.max(8, Math.min(innerWidth - 268, r.right - 260)) + "px";
  m.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-w]"); if (!b) return;
    m.remove();
    const res = await api(`/api/job/${encodeURIComponent(j.id)}/where`, { where: b.dataset.w });
    if (res && res.ok === false) toast(res.error || "Не получилось");
    else toast(j.state === "running" && j.stage === "cut" ? "Сохранил — сработает со следующей попытки нарезки" : "Готово: этот проект режется там");
    refresh();
  });
  setTimeout(() => document.addEventListener("click", function off(e) { if (!m.contains(e.target)) { m.remove(); document.removeEventListener("click", off); } }), 0);
}
async function act(id, action) {
  const r = await api(`/api/job/${encodeURIComponent(id)}/${action}`, {});
  if (r && r.ok === false && r.error) toast(r.error);
  refresh();
}
function acts(el, j) {
  const box = el.querySelector(".vacts");
  let html = "";
  if (j.state === "done") {
    html = `<button class="btn" data-a="new">Новый проект</button>`;
  } else if (j.state === "error") {
    html = `<button class="btn primary" data-a="retry">${String(j.error || "").includes("Прервано: VPN") ? "Продолжить" : "Повторить"}</button>`;
  }
  const key = j.state + (j.exists ? 1 : 0);
  if (box.dataset.key === key) return;
  box.dataset.key = key; box.innerHTML = html; box.classList.toggle("hidden", !html);
  box.querySelectorAll("[data-a]").forEach(b => b.onclick = () => {
    const a = b.dataset.a;
    if (a === "open") act(j.id, "open");
    else if (a === "retry") act(j.id, "retry");
    else if (a === "new") {
      el.classList.add("leaving"); act(j.id, "dismiss");
      setTimeout(() => { flip(() => { el.remove(); cards.delete(j.id); layout(); }); }, 320);
      $("text").focus();
    }
  });
}
function noteOf(j) {
  if (j.state === "parsing") return ["Разбираю задачу…", ""];
  if (j.state === "error") return [j.error || "Ошибка", "err"];
  if (j.paused) return ["На паузе · всё скачанное сохранено", "soft"];
  if (j.note) return [j.note, "warn"];
  if (j.state === "done") {
    const xml = j.outputs?.cut_xml || j.outputs?.reels_xml || j.outputs?.sync_xml;
    return [xml ? "Готово: " + xml.split("/").pop() : "Готово", "ok"];
  }
  const st = j.stages[j.stage];
  if (j.state === "waiting") return [st?.msg || "Ждёт", "warn"];
  const w = (j.warnings || []).length ? ` · ${j.warnings.length} предупр. синхронизации` : "";
  return [(st?.msg || "") + w, ""];
}
function pctText(p) { return (p < 10 && p > 0 ? p.toFixed(1) : Math.floor(p)) + "%"; }
function updateCard(el, j) {
  cards.get(j.id).job = j;
  el.querySelector(".vname").textContent = j.title || (j.state === "parsing" ? "Новый проект" : "Проект");
  el.querySelector(".vfb").classList.toggle("hidden", !j.fallback);
  const path = el.querySelector(".vpath");
  path.textContent = j.dir ? short(j.dir) : (j.text || "").slice(0, 120);
  path.classList.toggle("link", !!j.dir); path.title = j.dir ? "Открыть в Finder" : "";
  ["paused", "done", "error", "waiting", "parsing"].forEach(c => el.classList.toggle(c, c === "paused" ? !!j.paused : j.state === c));
  const pb = el.querySelector(".vpause");
  pb.innerHTML = j.paused ? I.play : I.pause; pb.title = j.paused ? "Продолжить" : "Пауза";
  pb.classList.toggle("off", j.state === "done" || j.state === "error");
  el.classList.toggle("nopause", j.state === "done" || j.state === "error");
  el.querySelector(".vfolder").classList.toggle("off", !j.exists);
  const wb = el.querySelector(".vwhere");
  const showW = !!j.where_eff && (j.wheres || []).length > 2 && !["done", "error"].includes(j.state)
    && (j.plan && j.plan.length ? j.plan : [{ id: "cut" }]).some(x => x.id === "cut");
  wb.classList.toggle("hidden", !showW);
  if (showW) {
    const lb = ((j.wheres || []).find(x => x.key === j.where_eff) || {}).label || j.where_eff;
    wb.querySelector("span").textContent = lb.replace("Windows (виртуалка)", "Mac");
    wb.classList.toggle("own", !!j.cut_where);
  }
  // overall bar (collapsed view)
  const ov = Math.max(0, Math.min(100, j.overall || 0));
  el.querySelector(".vsum .bar > i").style.width = ov.toFixed(1) + "%";
  el.querySelector(".vsum .vpct").textContent = j.state === "done" ? "100%" : pctText(ov);
  el.querySelector(".vsum").title = j.state === "waiting" ? (j.stages[j.stage]?.msg || "Ждёт")
    : j.paused ? "На паузе" : (j.overall_eta != null && j.state === "running" ? "Осталось ≈ " + fmtEta(j.overall_eta) : "");
  // per-stage bars (expanded view)
  // the steps this project has (from the phrase): rows are rebuilt only when the plan changes
  const plan = (j.plan && j.plan.length ? j.plan : STAGES.map(([id, label]) => ({ id, label })));
  const pkey = plan.map(x => x.id + ":" + x.label).join("|");
  const sbox = el.querySelector(".vstages");
  if (sbox.dataset.plan !== pkey) {
    sbox.dataset.plan = pkey;
    sbox.innerHTML = plan.map(x => `
        <div class="vst" data-st="${esc(x.id)}"><span class="vsn"><i class="vck">${I.ok}</i>${esc(x.label)}</span>
          <div class="bar"><i></i></div><span class="vpct">0%</span><span class="veta"></span></div>`).join("");
  }
  const curIdx = plan.findIndex(x => x.id === j.stage);
  plan.forEach(({ id: k }, i) => {
    const row = el.querySelector(`.vst[data-st="${k}"]`), s = j.stages[k] || {};
    const isCur = k === j.stage && j.state !== "done";
    row.classList.toggle("cur", isCur);
    row.classList.toggle("ok", !!s.done);
    row.classList.toggle("wait", !s.done && !isCur && (curIdx < 0 || i > curIdx));
    const pct = Math.max(0, Math.min(100, s.pct || 0));
    row.querySelector(".bar > i").style.width = pct.toFixed(1) + "%";
    row.querySelector(".vpct").textContent = s.done ? "100%" : pctText(pct);
    let eta = "";
    if (s.done) eta = "";
    else if (isCur && j.paused) eta = "пауза";
    else if (isCur && j.state === "waiting") eta = "ждёт";
    else if (isCur && s.eta != null) eta = "≈ " + fmtEta(s.eta);
    else if (isCur && j.state === "running") eta = "считаю…";
    if (isCur && k === "download" && s.speed && !j.paused) eta = (eta ? eta + " · " : "") + VG.fmtSize(s.speed) + "/с";
    row.querySelector(".veta").textContent = eta;
  });
  const [note, kind] = noteOf(j);
  const n = el.querySelector(".vnote");
  n.textContent = note; n.className = "vnote" + (kind ? " " + kind : "");
  acts(el, j);
}
function render() {
  const box = $("cards");
  const ids = new Set(state.jobs.map(j => j.id));
  for (const [id, c] of cards) if (!ids.has(id) && !c.el.classList.contains("leaving")) { c.el.remove(); cards.delete(id); }
  const fresh = state.jobs.filter(j => !cards.has(j.id) && !(pending.has(j.id) && j.state === "parsing"));
  const add = () => fresh.forEach(j => { const c = { el: cardSkeleton(j), job: j }; cards.set(j.id, c); box.prepend(c.el); });
  if (fresh.length) flip(() => { add(); layout(); }); 
  state.jobs.forEach(j => { const c = cards.get(j.id); if (c) updateCard(c.el, j); });
  if (pending.size && ![...pending].some(id => state.jobs.find(j => j.id === id && j.state === "parsing"))) { pending.clear(); spin(false); }
  VG.veTasks.render(state.tasks || [], box);
  layout();
  const t = state.ui?.toggle;
  if (t != null && render.toggle !== undefined && t !== render.toggle) box.querySelectorAll(".vcard .varrow")[state.ui.index || 0]?.click();
  render.toggle = t ?? null;
  const so = state.ui?.settings;
  if (so != null && render.settings !== undefined && so !== render.settings) { if (so % 2) openSettings(); else G("settings").classList.add("hidden"); }
  render.settings = so ?? null;
  const b = state.base || {};
  G("ve-baseState") && (G("ve-baseState").textContent = b.path ? (b.ok ? short(b.path) : "диск не подключён") : "не выбрана");
  G("ve-baseState")?.classList.toggle("bad", !b.ok);
  const L = state.llm || {};
  let ready = false, txt = "…";
  if (!state.prompt.ready) txt = "ждёт скилл нарезки";
  else if (L.backend === "codex") { ready = !!state.codex.logged_in; txt = ready ? "Codex готов ✓" : "нужен вход в Codex"; }
  else if (["grok", "claude_cli", "local"].includes(L.backend)) {
    ready = true; txt = ({ grok: "Grok", claude_cli: "Claude Code", local: "Локальная модель" })[L.backend] + " режет ✓";
  }
  else if (L.backend === "claude") {
    ready = L.vpn_ok && L.claude && L.claude_cred;
    txt = !L.vpn_ok ? ("нужен " + (L.vpn_word || "VPN CA/US")) : (L.vm_state !== "running" ? "Claude в Windows · VG запустит" : (ready ? "Claude готов ✓" : "Claude: нужен вход"));
  }
  G("ve-setState") && (G("ve-setState").textContent = txt);
  G("ve-setState")?.classList.toggle("bad", !ready);
  $("hint").textContent = b.ok ? ""
    : (b.path ? "Диск не подключён — новые проекты пойдут в «Загрузки»" : "Папка для исходников не выбрана — пока всё идёт в «Загрузки» · ⚙");
}
function layout() { $("wrap").classList.toggle("has-cards", cards.size + VG.veTasks.count() > 0); }
async function refresh() {
  try { const r = await api("/api/state"); if (r.ok) { state = r; render(); } } catch {}
}
function schedule() {
  clearTimeout(pollT);
  const busy = state.jobs.some(j => ["running", "parsing", "waiting"].includes(j.state)) || VG.veTasks.busy(state.tasks);
  pollT = setTimeout(async () => { await refresh(); schedule(); }, VG.mode === "ve" ? (busy ? 600 : 2000) : 3000);
}

/* ---------- settings (gear in the drawer) ---------- */
async function openSettings() {
  if (VG.openSettings) return VG.openSettings();
  G("settings").classList.remove("hidden");
  const r = await api("/api/settings");
  fillSettings(r);
}
function fillSettings(r) {
  const b = r.base || {};
  G("set-basePath").textContent = b.path ? short(b.path) : "не выбрана";
  G("set-baseState").textContent = b.path ? (b.ok ? "подключена ✓" : "сейчас не подключена — качаю в «Загрузки», продолжу сам, когда подключишь")
    : "пока проекты идут в «Загрузки»";
  G("set-baseState").className = "sstate" + (b.ok ? " ok" : " bad");
  G("set-clear").classList.toggle("hidden", !b.path);
  if (r.codex) {
    G("set-codex").textContent = !r.codex.installed ? "не установлен" : (r.codex.logged_in ? "вошёл ✓ · разбирает задачи и режет" : "нужен вход: один раз через ChatGPT");
    G("set-login").classList.toggle("hidden", !r.codex.installed || r.codex.logged_in);
  }
  const L = r.llm;
  if (L) {
    const vm = L.vm, cl = L.claude || {}, v = L.vpn || {};
    const VMS = { running: "запущена ✓", stopped: "выключена — VG запустит сам", suspended: "на паузе — VG разбудит сам",
                  paused: "на паузе — VG разбудит сам", starting: "запускается…", stopping: "выключается… (если зависла — закрой Windows в Parallels)",
                  resuming: "просыпается…", suspending: "уходит на паузу…" };
    G("set-vm").textContent = vm ? `${vm.name}: ${VMS[vm.state] || vm.state}` : "виртуалка Parallels не найдена";
    G("set-claude").textContent = !vm ? "—" : (!L.claude ? "Claude Code: проверю, когда Windows запущена"
      : !cl.ok ? "Claude Code в Windows не найден"
      : `Claude Code ${(cl.version || "").replace(/\s*\(.*\)/, "")} · ${cl.cred ? "вошёл ✓" : "нужен вход: claude → /login"}`
        + (cl.home ? "" : " · Windows не видит папки Mac"));
    G("set-vpn").textContent = v.country ? (v.ok ? `VPN: ${v.country} ✓` : `VPN: сейчас ${v.country}, нужен ${v.word || "VPN CA/US"}`) + (v.vpn ? " · " + v.vpn : "")
      : "VPN: не могу узнать страну (нет интернета?)";
    G("set-vpn").className = "sstate" + (v.ok ? " ok" : " bad");
  }
  if (r.cut) fillCut(r.cut, r.prompt);
}
const SKSRC = { user: "свой", project: "проект", app: "приложение", plugin: "плагин" };
function fillCut(c, pr) {
  const sel = G("set-cutSkill"), sk = c.skill;
  let html = `<option value="">Авто${c.auto ? " · " + esc(c.auto) : " · не нашёл"}</option>`;
  (c.skills || []).forEach(x => { html += `<option value="${esc(x.name)}">${esc(x.name)} · ${SKSRC[x.source] || x.source}</option>`; });
  if (c.cut_skill && !(c.skills || []).some(x => x.name === c.cut_skill)) html += `<option value="${esc(c.cut_skill)}">${esc(c.cut_skill)}</option>`;
  sel.innerHTML = html; sel.value = c.cut_skill || "";
  G("set-skill").title = sk && sk.path ? sk.path : "";
  G("set-skill").textContent = sk ? `${sk.name}${sk.auto ? " · найден сам" : ""} · живой из Windows`
    : "скилл не найден — открой CC → ⚙ Скиллы, чтобы VG прочитал список из Windows";
  if (pr) G("set-prompt").textContent = pr ? (sk ? "запасной промпт (для Codex): " : "промпт: ") + (pr.ready ? "готов · " : "пустой · ") + short(pr.path) : "";
  G("set-cutModel").value = c.cut_model; G("set-cutEffort").value = c.cut_effort;
  const es = G("set-cutEngine");
  if (es && c.engines) {   // «Нейронка для нарезки»: auto · Claude Code · Codex · Grok · downloaded local models
    es.innerHTML = c.engines.map(x => `<option value="${esc(x.key)}"${x.ok ? "" : " disabled"}>${esc(x.label)}${x.ok ? "" : " — нет"}</option>`).join("");
    es.value = c.engine || "auto";
    const cur = c.engines.find(x => x.key === es.value) || {};
    G("set-cutEngNote").textContent = es.value === "auto" ? "Авто: Claude Code, если доступен, иначе Codex"
      : es.value.startsWith("local:") ? "Локально: модель получает расшифровку и отдаёт список кусков, XML собирает VG"
      : `${cur.label}: читает промпт нарезки и сам пишет XML`;
    G("set-vmRow")?.classList.toggle("hidden", !(es.value === "auto" || es.value === "claude") || WIN);
  }
  const ws = G("set-cutWhere");
  if (ws && c.wheres) {    // where Claude Code cuts (2026-12-07): PC · server · VM · this computer · auto
    ws.innerHTML = c.wheres.map(x => `<option value="${esc(x.key)}">${esc(x.label)}</option>`).join("");
    ws.value = c.where || "auto";
    const cur = c.wheres.find(x => x.key === ws.value) || {};
    G("set-cutWhereNote").textContent = cur.note || "";
    const claudeOn = !es || es.value === "auto" || es.value === "claude";
    G("set-whereRow").classList.toggle("hidden", !claudeOn || c.wheres.length < 3);   // only auto + one place: no choice
    if (G("set-vmRow")) G("set-vmRow").classList.toggle("hidden", !claudeOn || WIN || !["vm", "auto"].includes(ws.value));
  }
}
async function saveCut(k, v) {
  const r = await api("/api/settings", { [k]: v });
  if (r && r.ok && r.cut) { fillCut(r.cut, null); toast("Сохранено"); api("/api/recheck", {}); }
}

function init() {
  $("form").addEventListener("submit", submit);
  $("text").addEventListener("input", autosize);
  $("text").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); } });
  $("mic").onclick = micClick;
  const up0 = VG.ibar($("form"), $("text"));
  ibarUpd = () => { up0(); if (VG.veTasks.inputs().length) $("form").classList.add("has-text"); };
  $("plus").onclick = () => VG.veTasks.plusMenu($("plus"));
  VG.veTasks.loadCatalog();
  $("openBase").onclick = () => { const b = state.base || {}; api("/api/open-path", { path: b.ok ? b.path : b.fallback }); };
  $("openSettings").onclick = () => { VG.openDrawer(false); openSettings(); };
  G("set-close").onclick = () => G("settings").classList.add("hidden");
  G("settings").addEventListener("click", (e) => { if (e.target === G("settings")) G("settings").classList.add("hidden"); });
  G("set-pick").onclick = async () => {
    if (!window.pywebview?.api?.pick_folder) { toast("Выбор папки работает в приложении"); return; }
    const p = await window.pywebview.api.pick_folder(state.base?.path || null);
    if (!p) return;
    const r = await api("/api/settings", { base: p });
    if (!r.ok) { toast(r.error); return; }
    fillSettings(r); refresh(); toast("Папка сохранена");
  };
  G("set-clear").onclick = async () => { const r = await api("/api/settings", { base: "" }); fillSettings(r); refresh(); };
  G("set-login").onclick = () => { api("/api/codex-login", {}); toast(`Открыл ${WIN ? "командную строку" : "Терминал"}: войди через ChatGPT в браузере`); };
  G("set-recheck").onclick = async () => { G("set-claude").textContent = "проверяю…"; const r = await api("/api/settings?force=1"); fillSettings(r); api("/api/recheck", {}); };
  G("set-cutSkill").onchange = (e) => saveCut("cut_skill", e.target.value);
  G("set-cutModel").onchange = (e) => saveCut("cut_model", e.target.value);
  G("set-cutEffort").onchange = (e) => saveCut("cut_effort", e.target.value);
  G("set-cutEngine") && (G("set-cutEngine").onchange = (e) => saveCut("cut_engine", e.target.value));
  G("set-cutWhere") && (G("set-cutWhere").onchange = (e) => saveCut("cut_where", e.target.value));
  refresh().then(schedule);
  // cut readiness (Codex login / cutting skill): re-check as soon as the window comes back
  window.addEventListener("focus", () => { if (state.jobs.some(j => j.state === "waiting")) api("/api/recheck", {}).then(refresh); });
}
async function onKey(e) {
  if (e.key === "Escape" && rec) { cancelRec(); return; }
  const t = $("text");
  if (e.metaKey && document.activeElement === t && window.pywebview) {
    if (e.key === "v" || e.key === "м") {
      e.preventDefault();
      const txt = (await window.pywebview.api.paste() || "");
      const s = t.selectionStart, en = t.selectionEnd;
      t.value = t.value.slice(0, s) + txt + t.value.slice(en);
      t.selectionStart = t.selectionEnd = s + txt.length; autosize();
    } else if (e.key === "a" || e.key === "ф") { e.preventDefault(); t.select(); }
    return;
  }
  if (document.activeElement !== t && !e.metaKey && !e.ctrlKey && e.key.length === 1 && !VG.drawerOpen()
      && G("settings").classList.contains("hidden")) t.focus();
}
function renderHistory(box, items) {
  if (!items.length) { box.innerHTML = '<div class="empty">Пока пусто. Здесь будут папки проектов.</div>'; return; }
  box.innerHTML = "";
  items.forEach(h => {
    const el = document.createElement("div");
    el.className = "hitem";
    el.title = h.offline ? "Диск не подключён" : "Открыть папку в Finder";
    const parts = String(h.path).split(/[\\/]/);
    el.innerHTML = `<div class="badge">${h.type === "talking_head" ? "ГГ" : "ПК"}</div>
      <div class="tx"><span class="name">${esc(h.title || parts.slice(-2).join(" / "))}</span>
      <span class="meta${h.offline ? " gone" : ""}">${esc(h.offline ? "диск отключён · " + short(h.path) : short(h.path))}</span>
      <span class="meta">${esc(VG.fmtWhen(h.ts))}</span></div>
      <div class="hacts"><button data-a="del" title="Убрать из истории (папка останется)">${VG.icon.del}</button></div>`;
    el.onclick = (ev) => {
      if (ev.target.closest("[data-a]")?.dataset.a === "del") return VG.deleteHistory(h.id);
      if (!h.offline) api("/api/open-path", { path: h.path });
    };
    box.appendChild(el);
  });
}

VG.modes.ve = {
  init, onKey, renderHistory, openSettings, fillSettings, refresh, layout,
  ibarRefresh: () => ibarUpd(),
  onDrop(paths) { VG.veTasks.addInputs(paths); setMsg("Теперь напиши, что сделать: «синхронизируй», «нарежь на 3 части», «прогони через Topaz»…", "soft"); },
  onShow() { setTimeout(() => $("text").focus(), 120); refresh(); schedule(); },
  onDrawer: refresh,
  onBrowserDrop(e) {
    const txt = e.dataTransfer?.getData("text/uri-list") || e.dataTransfer?.getData("text/plain");
    if (txt && /^https?:\/\//.test(txt.trim())) { const t = $("text"); t.value = (t.value.trim() + " " + txt.trim().split("\n")[0]).trim(); autosize(); t.focus(); }
  },
};
})();
