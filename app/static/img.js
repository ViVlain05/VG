/* IMG — FLUX 3 Image Klein on this Mac: prompt + up to 10 reference images -> pictures in ~/Pictures/VG IMG.
   Its own view (third in the AI group: CC · LAI · IMG). Each history entry is a chat (HIV-14): generations and edits are
   messages; a follow-up prompt edits the latest picture (the «Правка» chip above the input — × makes a new picture);
   a click on a picture opens the editor (img_edit.js: objects / brush / lasso + one «Сгенерировать»). */
(() => {
const $ = (id) => document.getElementById("img-" + id);
const api = (p, b) => VG.api("/img" + p, b);
const { esc, toast } = VG;
const MAX_REFS = 10;
const IMG_RE = /\.(png|jpe?g|webp|gif|heic|heif|bmp|tiff?)$/i;
const I = {
  open: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4"/></svg>',
  finder: VG.icon.finder, copy: VG.icon.copy, del: VG.icon.del,
  down: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11M7.5 10.5 12 15l4.5-4.5"/><path d="M5 19.5h14"/></svg>',
  again: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 5v6h-6"/></svg>',
  edit: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16z"/></svg>',
  stop: '<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6.5" y="6.5" width="11" height="11" rx="2.5"/></svg>',
  chat: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 18.5V6.5A2.5 2.5 0 0 1 7.5 4h9A2.5 2.5 0 0 1 19 6.5v6a2.5 2.5 0 0 1-2.5 2.5H9z"/></svg>',
  send: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 5.5v6a2.5 2.5 0 0 1-2.5 2.5H6"/><path d="M10 10l-4 4 4 4"/></svg>',
  img: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><circle cx="9" cy="10" r="1.6"/><path d="M20 16l-4.5-4.5L7 19.5"/></svg>',
};
const mediaUrl = (p, v) => "/cc/api/media?path=" + encodeURIComponent(p) + (v ? "&v=" + v : "");
const base = (p) => String(p).split("/").pop();

let S = { sessions: [], presets: [], settings: {}, model: {}, memory: {}, worker: {} };
let cur = null, sess = null, refs = [], preset = null, nImg = 1, upsample = false, editOf = null, where = null;
let target = null, targetOff = false;          // the picture a follow-up prompt edits: {path, gen, k}
let pollT = 0, shown = false, menuFor = null, tightWarned = false;

/* ---------- panel ---------- */
const G = () => document.getElementById("view-img");
function setPanel(open) { G().classList.toggle("panel-open", open); document.body.classList.toggle("cc-panel-open", open); }
function togglePanel() { setPanel(!G().classList.contains("panel-open")); }

/* ---------- data ---------- */
async function loadState() {
  let r; try { r = await api("/api/state"); } catch { return; }
  if (!r || !r.ok) return;
  S = r;
  if (preset == null) { preset = S.settings.preset || "1:1"; nImg = S.settings.n || 1; upsample = !!S.settings.upsample; }
  if (where == null) where = S.route || "auto";                 // Settings → Устройства (auto = by Dima's order)
  renderList(); renderSide(); renderOpts(); renderNote();
}
async function loadSession() {
  if (!cur) { sess = null; return; }
  let r; try { r = await api(`/api/session/${cur}`); } catch { return; }
  if (!r.ok) { cur = null; sess = null; return; }
  sess = r.session;
}
const running = () => !!(sess && sess.items.some(g => g.status === "running" || g.status === "queued"));
async function poll() {
  clearTimeout(pollT);
  if (!shown) return;
  await loadState();
  if (cur) { await loadSession(); renderFeed(); }
  pollT = setTimeout(poll, S.busy || running() ? 1000 : 5000);
}

/* ---------- sidebar: generations + model box ---------- */
/* The list is polled every 1–5 s: rebuilding it reloaded every thumbnail (the history blinked black/white).
   Rows are kept by id and a thumbnail <img> is only replaced when its picture changes. */
const rowCache = new Map();
function renderList() {
  const box = $("list");
  if (!S.sessions.length) { box.innerHTML = '<div class="img-empty">Тут будут твои генерации</div>'; rowCache.clear(); return; }
  box.querySelector(".img-empty")?.remove();
  const ids = new Set(S.sessions.map(x => x.id));
  for (const [id, row] of rowCache) if (!ids.has(id)) { row.remove(); rowCache.delete(id); }
  S.sessions.forEach((x, i) => {
    let row = rowCache.get(x.id);
    if (!row) { row = document.createElement("div"); row.style.paddingLeft = "10px"; rowCache.set(x.id, row); }
    row.className = "cc-row ch img-row" + (x.id === cur ? " on" : "");
    if (box.children[i] !== row) box.insertBefore(row, box.children[i] || null);
    const live = x.status === "running" || x.status === "queued";
    const sig = JSON.stringify([x.thumb, x.title, x.source, live]);
    if (row._sig !== sig) {
      const old = row.querySelector("img.th");
      const src = x.thumb ? mediaUrl(x.thumb) : "";
      row.innerHTML = (src ? "" : `<span class="th none">${I.img}</span>`)
        + `<span class="nm">${esc(x.title)}</span>` + (x.source === "vm" ? '<span class="img-vm" title="Запрос из Windows (VM)">VM</span>' : "") + (live ? '<i class="img-live"></i>' : "");
      if (src) {
        let im = old && old.getAttribute("src") === src ? old : null;
        if (!im) { im = document.createElement("img"); im.className = "th"; im.alt = ""; im.decoding = "async"; im.src = src; }
        row.prepend(im);
      }
      row._sig = sig;
    }
    row.title = `${x.title} · ${x.count} шт. · ${VG.fmtWhen(x.updated)} · правый клик — удалить из истории`;
    row.onclick = () => openSession(x.id);
    row.oncontextmenu = (e) => {
      e.preventDefault();
      openMenu(row, '<button class="mi" data-v="del">Удалить из истории</button><div class="mh">Файлы в «Картинки/VG IMG» останутся</div>', async () => {
        const r = await api(`/api/session/${x.id}/delete`, {});
        if (!r.ok) { toast(r.error); return; }
        if (cur === x.id) newSession();
        S = r; renderList();
      }, { x: e.clientX, y: e.clientY });
    };
  });
}
function renderSide() {
  const m = S.model || {}, w = S.worker || {}, mem = S.memory || {};
  let st;
  if (!m.installed) st = m.downloading ? `Качается: ${VG.fmtSize(m.bytes)} из ${VG.fmtSize(m.total)}` : "Модель не скачана";
  else if (w.state === "ready") st = "В памяти" + (w.low_memory ? " · экономный режим" : "") + (w.load_s ? ` · загрузка ${Math.round(w.load_s)} с` : "");
  else if (w.state === "starting") st = "Загружается в память…";
  else st = "Не в памяти — загрузится при генерации";
  $("side").innerHTML = `<div class="img-model"><b>FLUX 3 Image Klein</b><small>8-bit · MLX · ${esc(st)}</small>`
    + (mem.avail_gb != null ? `<small>Свободно памяти ≈ ${String(mem.avail_gb).replace(".", ",")} ГБ</small>` : "")
    + (w.state === "ready" && !S.busy ? '<button type="button" class="img-unload" id="img-unload">Выгрузить из памяти</button>' : "")
    + "</div>";
  const u = $("unload");
  if (u) u.onclick = async () => { const r = await api("/api/unload", {}); if (!r.ok) toast(r.error); else { S = r; renderSide(); toast("FLUX выгружен из памяти"); } };
}
function renderNote() {
  const m = S.model || {}, mem = S.memory || {}, n = $("note");
  let t = "", cls = "";
  if (!m.installed) {
    t = m.downloading ? `Модель FLUX качается: ${VG.fmtSize(m.bytes) || "0"} из ${VG.fmtSize(m.total)} (${Math.floor(100 * (m.bytes || 0) / (m.total || 1))}%). Генерация включится, когда докачается.`
      : !m.runtime ? "IMG ещё не установлен на этом Mac" : "Модель FLUX не скачана";
    cls = "warn";
  }                                              // the «Открыто: … экономный режим» line is not shown (Dima: takes space)
  if (mem.tight && !tightWarned) {               // under 2 GB free: one pop-up, then quiet until memory recovers
    tightWarned = true;
    toast(`Мало памяти: свободно ${String(mem.avail_gb).replace(".", ",")} ГБ — закрой что-нибудь тяжёлое или считай на компе`);
  } else if (!mem.tight) tightWarned = false;
  n.textContent = t; n.className = "img-note" + (cls ? " " + cls : "") + (t ? "" : " hidden");
  $("send").disabled = where === "pc" ? !(S.pc || {}).online : where === "auto" ? !(m.installed || (S.pc || {}).online) : !m.installed;
}

/* ---------- options under the prompt ---------- */
function presetOf(k) { return (S.presets || []).find(p => p.key === k); }
function renderOpts() {
  const p = preset === "ref" ? null : presetOf(preset);
  $("sizeName").textContent = target ? "Как у картинки" : preset === "ref" ? "По референсу" : p ? `${p.label} · ${p.w}×${p.h}` : "1:1";
  $("size").disabled = !!target;
  $("nName").textContent = nImg === 1 ? "1 картинка" : `${nImg} картинки`;
  const pc = S.pc || {};
  $("whereName").textContent = where === "auto" ? "Авто" : where === "pc" ? "Компьютер" + (pc.online ? "" : " · не в сети") : "MacBook";
  $("where").classList.toggle("warn", where === "pc" && !pc.online);
  const up = $("up");
  up.classList.toggle("hidden", !S.upsampler || where === "pc");
  up.classList.toggle("on", !!upsample && !!S.upsampler);
}
function sizeMenu() {
  let html = '<div class="mh">Формат</div>';
  if (refs.length === 1) html += `<button class="mi${preset === "ref" ? " on" : ""}" data-v="ref"><span>По референсу</span><small>размер как у картинки</small></button>`;
  (S.presets || []).forEach(p => {
    html += `<button class="mi${p.key === preset ? " on" : ""}" data-v="${p.key}"><span>${p.label}</span><small>${p.w}×${p.h} · ${esc(p.hint)}</small></button>`;
  });
  openMenu($("size"), html, (v) => { preset = v; renderOpts(); });
}
function whereMenu() {
  const pc = S.pc || {};
  const pcNote = !pc.online ? "не в сети — включи комп" : pc.busy ? pc.busy + " — подождёт" : "свободен · RTX 3070 Ti";
  const html = '<div class="mh">Где считать</div>'
    + `<button class="mi${where === "auto" ? " on" : ""}" data-v="auto"><span>Авто</span><small>первое свободное по порядку из настроек</small></button>`
    + `<button class="mi${where === "mac" ? " on" : ""}" data-v="mac"><span>MacBook</span><small>здесь, FLUX 8-bit · MLX</small></button>`
    + `<button class="mi${where === "pc" ? " on" : ""}" data-v="pc"><span>Компьютер</span><small>${esc(pcNote)}</small></button>`;
  openMenu($("where"), html, (v) => { where = v; renderOpts(); renderNote(); VG.api("/api/devices", { route: { img: v } }).catch(() => {}); });
}
function nMenu() {
  let html = '<div class="mh">Сколько вариантов</div>';
  [1, 2, 3, 4].forEach(k => { html += `<button class="mi${k === nImg ? " on" : ""}" data-v="${k}"><span>${k === 1 ? "1 картинка" : k + " картинки"}</span><small>${k === 1 ? "" : "seed, seed+1…"}</small></button>`; });
  openMenu($("n"), html, (v) => { nImg = +v; renderOpts(); });
}
function openMenu(btn, html, onPick, at) {
  if (menuFor === btn && !at) { closeMenu(); return; }
  closeMenu();
  const m = $("menu"); m.innerHTML = html; m.className = "cc-menu img-menu";
  menuFor = btn; if (!at) btn.classList.add("open");
  const mh = m.offsetHeight, mw = m.offsetWidth;
  if (at) {
    m.style.top = Math.max(10, Math.min(window.innerHeight - mh - 10, at.y + 2)) + "px";
    m.style.left = Math.max(10, Math.min(window.innerWidth - mw - 10, at.x + 2)) + "px";
  } else {
    const r = btn.getBoundingClientRect(), up = r.top - mh - 8 > 10;
    m.style.top = (up ? r.top - mh - 6 : r.bottom + 6) + "px";
    m.style.left = Math.max(10, Math.min(window.innerWidth - mw - 10, r.left)) + "px";
  }
  m.onclick = (e) => { const it = e.target.closest("[data-v]"); if (!it) return; closeMenu(); onPick(it.dataset.v); };
}
function closeMenu() { if (menuFor) menuFor.classList.remove("open"); menuFor = null; $("menu").className = "cc-menu img-menu hidden"; }

/* ---------- references ---------- */
function addRefs(paths) {
  const imgs = (paths || []).filter(p => IMG_RE.test(p)), skipped = (paths || []).length - imgs.length;
  imgs.forEach(p => { if (!refs.includes(p) && refs.length < MAX_REFS) refs.push(p); });
  if (skipped) toast("В IMG можно добавить только картинки");
  if (imgs.length && refs.length >= MAX_REFS) toast(`Максимум ${MAX_REFS} референсов`);
  if (refs.length !== 1 && preset === "ref") preset = S.settings.preset && S.settings.preset !== "ref" ? S.settings.preset : "1:1";
  renderRefs(); renderOpts();
}
function latestResult() {
  const items = (sess && sess.items) || [];
  for (let i = items.length - 1; i >= 0; i--) {
    const g = items[i], rs = (g.results || []).filter(r => r.exists !== false);
    if (rs.length) return { path: rs[rs.length - 1].path, gen: g.id, k: (g.results || []).indexOf(rs[rs.length - 1]) };
  }
  return null;
}
function syncTarget() {                         // default: a follow-up edits the newest picture of this chat
  const l = latestResult();
  if (!l) { target = null; return; }
  if (targetOff) { if (target && target.path !== l.path) target = null; return; }
  if (!target || target.auto) target = Object.assign({ auto: true }, l);
}
function setTarget(t) { target = t; targetOff = !t; renderRefs(); renderOpts(); $("text").focus(); }
function renderRefs() {
  const tg = target ? `<span class="cc-chip img-ref img-target" title="Следующий промпт поправит эту картинку — × чтобы нарисовать новую"><img alt="" src="${mediaUrl(target.path)}"><span>Правка этой картинки</span><button type="button" data-t="edit" class="ie-open" title="Открыть в редакторе">${I.edit}</button><button type="button" data-t="x" title="Новая картинка вместо правки">${I.del}</button></span>` : "";
  $("refs").innerHTML = tg + refs.map((p, i) => `<span class="cc-chip img-ref" title="${esc(p)}"><img alt="" src="${mediaUrl(p)}"><span>${esc(base(p))}</span><button type="button" data-i="${i}" title="Убрать">${I.del}</button></span>`).join("");
  $("form").classList.toggle("has-files", refs.length > 0 || !!target);
  $("text").placeholder = target ? "Опиши свои правки…" : refs.length ? (editOf ? "Что изменить на картинке…" : "Что сделать с референсами…") : "Опиши картинку: что в кадре, свет, стиль…";
  renderSend();
}
async function pickRefs() {
  if (!window.pywebview?.api?.pick_any) { toast("Выбор файлов работает в приложении — или перетащи картинки в окно"); return; }
  const got = await window.pywebview.api.pick_any(null);
  addRefs(got || []);
}

/* ---------- feed ---------- */
function setLayout(on) { $("main").classList.toggle("chat", on); }
function genMeta(g) {
  const sz = g.width ? `${g.width}×${g.height}` : "по референсу";
  if (g.preset === "edit") return [`seed ${g.seed}`, g.low_memory ? "экономный режим" : ""].filter(Boolean).join(" · ");
  return [g.preset === "ref" ? "по референсу" : g.preset, g.preset === "ref" ? "" : sz, `seed ${g.seed}`, g.n > 1 ? `${g.n} шт.` : "",
          g.upsample ? "улучшенный промпт" : "", g.low_memory ? "экономный режим" : ""].filter(Boolean).join(" · ");
}
function card(g, r, k) {
  const el = document.createElement("div");
  el.className = "img-card" + (r.exists ? "" : " gone");
  const ar = g.width ? `${g.width} / ${g.height}` : "1 / 1";
  const t = r.record && r.record.generate_s ? ` · ${Math.round(r.record.generate_s)} с` : "";
  el.innerHTML = (r.exists ? `<button type="button" class="pic" data-a="editor" title="Открыть в редакторе: наведи на объект или выдели кистью" style="aspect-ratio:${ar}"><img alt="" loading="lazy" src="${mediaUrl(r.path, g.id + k)}"></button>`
      : `<div class="pic none" style="aspect-ratio:${ar}">${I.img}<span>Файл перемещён или удалён</span></div>`)
    + `<div class="img-pills" title="seed ${r.seed}${t}">
        <button type="button" data-a="copy_image" title="Скопировать саму картинку — вставь куда угодно">${I.copy}<span>Копировать</span></button>
        <button type="button" data-a="download" title="Сохранить копию в «Загрузки»">${I.down}<span>Скачать</span></button>
        <button type="button" data-a="reveal" title="Открыть папку и выделить файл">${I.finder}<span>${/Win/.test(navigator.platform) ? "В проводнике" : "В Finder"}</span></button>
        <button type="button" data-a="again" title="То же самое с новым seed">${I.again}<span>Ещё вариант</span></button>
        <button type="button" data-a="target" title="Следующий промпт в чате поправит эту картинку">${I.chat}<span>Править в чате</span></button>
        <button type="button" data-a="editor" title="Выделить объекты или области и дать правки прямо на картинке">${I.edit}<span>Редактировать</span></button>
      </div>`;
  el.onclick = async (e) => {
    const b = e.target.closest("[data-a]"); if (!b) return;
    const a = b.dataset.a;
    if (a === "copy_image" || a === "download") {
      const x = await VG.api("/cc/api/media/open", { path: r.path, how: a });
      if (!x.ok) { toast(x.error || "Не получилось"); return; }
      toast(a === "download" ? "Сохранено в «Загрузки»" : "Картинка скопирована — вставляй");
      return;
    }
    if (a === "again") {
      if (g.edit) { againEdit(g); return; }
      submit({ prompt: g.prompt, refs: g.refs, preset: g.preset, n: 1, seed: "", upsample: g.upsample }); return;
    }
    if (a === "target" || a === "editor") {
      if (!r.exists) { toast("Файла уже нет"); return; }
      if (a === "target") { setTarget({ path: r.path, gen: g.id, k }); return; }
      openEditor(r.path, { gen: g.id, k }); return;
    }
    const x = await VG.api("/cc/api/media/open", { path: r.path, how: a });
    if (!x.ok) toast(x.error || "Не получилось");
  };
  return el;
}
function progress(g) {
  const el = document.createElement("div");
  el.className = "img-prog";
  const pct = g.status === "running" && g.steps ? Math.round(100 * ((g.img_k || 0) * g.steps + (g.step || 0)) / (g.steps * g.n)) : 0;
  const stepTxt = g.phase === "gen" ? `шаг ${g.step || 0}/${g.steps}${g.n > 1 ? ` · картинка ${(g.img_k || 0) + 1} из ${g.n}` : ""}` : "";
  const eta = g.eta ? `осталось ~${VG.fmtClock(g.eta)}` : "";
  el.innerHTML = `<div class="top"><span class="tx">${esc(g.status === "queued" ? "В очереди…" : g.status_text || "Готовлю…")}</span>
      <button type="button" class="stop" title="Остановить">${I.stop}<span>Стоп</span></button></div>
    <div class="track"><i style="width:${pct}%"></i></div>
    <div class="sub"><span>${esc(stepTxt)}</span><span>${esc(eta)}</span></div>`;
  el.querySelector(".stop").onclick = async () => {
    const r = await api("/api/stop", { gen: g.id });
    if (!r.ok) toast(r.error); else { el.querySelector(".tx").textContent = "Останавливаю…"; }
  };
  return el;
}
function editBubble(g) {
  const e = g.edit, regs = e.regions || [];
  const list = regs.map((r, i) => `<li><b>${i + 1}</b><span>${r.label ? `<em>${esc(r.label)}</em> ` : ""}${esc(r.text)}</span>${r.ref ? `<img alt="" title="${esc(r.ref)}" src="${mediaUrl(r.ref)}">` : ""}</li>`).join("");
  const extra = (g.refs || []).slice(1).filter(p => !regs.some(r => r.ref === p));
  return `<div class="img-q edit"><div class="src"><img alt="" title="${esc(e.source)}" src="${mediaUrl(e.source)}"><span>${regs.length ? `Правки на картинке · ${regs.length}` : "Правка картинки"}</span></div>`
    + (list ? `<ol class="eds">${list}</ol>` : "")
    + (e.text ? `<div class="pr">${esc(e.text)}</div>` : "")
    + (extra.length ? `<div class="rf">${extra.map(p => `<img alt="" title="${esc(p)}" src="${mediaUrl(p)}">`).join("")}</div>` : "")
    + `<div class="meta">${esc([e.composite ? "остальное не трогаю" : "", e.mode === "annotated" ? "разметка" : "", `seed ${g.seed}`, g.low_memory ? "экономный режим" : ""].filter(Boolean).join(" · "))}</div></div>`;
}
function renderFeed() {
  const box = $("feed");
  const items = (sess && sess.items) || [];
  setLayout(items.length > 0);
  const top = box.scrollTop, near = box.scrollHeight - top - box.clientHeight < 120;
  const sig = JSON.stringify(items.map(g => [g.id, g.status, g.step, g.img_k, g.status_text, g.eta, (g.results || []).length]));
  if (box.dataset.sig === sig) { renderSend(); return; }
  box.dataset.sig = sig;
  const before = target && target.path;
  syncTarget();
  if ((target && target.path) !== before) { renderRefs(); renderOpts(); }
  // only the generation that changed is redrawn: rebuilding the whole feed on every step threw the reader to the top
  const old = new Map([...box.children].map(el => [el.dataset.id, el])), ids = new Set(items.map(g => String(g.id)));
  old.forEach((el, id) => { if (!ids.has(id)) el.remove(); });
  items.forEach((g, i) => {
    const gs = JSON.stringify(g), was = old.get(String(g.id));
    if (was && was._sig === gs) { if (box.children[i] !== was) box.insertBefore(was, box.children[i] || null); return; }
    const blk = document.createElement("div"); blk.className = "img-gen"; blk.dataset.id = g.id; blk._sig = gs;
    blk.innerHTML = g.edit ? editBubble(g) : `<div class="img-q"><div class="pr">${esc(g.prompt)}</div>`
      + (g.refs && g.refs.length ? `<div class="rf">${g.refs.map(p => `<img alt="" title="${esc(p)}" src="${mediaUrl(p)}">`).join("")}</div>` : "")
      + `<div class="meta">${esc(genMeta(g))}</div></div>`;
    const grid = document.createElement("div"); grid.className = "img-grid" + ((g.n > 1 || (g.results || []).length > 1) ? " multi" : "") + (g.height > g.width ? " tall" : "");
    (g.results || []).forEach((r, k) => grid.appendChild(card(g, r, k)));
    if (g.status === "running" || g.status === "queued") {
      const ph = document.createElement("div"); ph.className = "img-card ph";
      ph.innerHTML = `<div class="pic" style="aspect-ratio:${g.width ? `${g.width} / ${g.height}` : "1 / 1"}"></div>`;
      grid.appendChild(ph);
    }
    if (grid.children.length) blk.appendChild(grid);
    if (g.status === "running" || g.status === "queued") blk.appendChild(progress(g));
    else if (g.status === "error") blk.insertAdjacentHTML("beforeend", `<div class="img-err">${esc(g.status_text || "Ошибка")}</div>`);
    else if (g.status === "cancelled" || g.status_text === "Остановлено") blk.insertAdjacentHTML("beforeend", '<div class="img-err soft">Остановлено</div>');
    if (was) was.replaceWith(blk); else box.insertBefore(blk, box.children[i] || null);
  });
  box.scrollTop = near ? box.scrollHeight : top;       // reading above: stay there
  renderSend();
}
/* the send button turns into a big «Стоп» while this chat renders and the input is empty */
function renderSend() {
  const b = $("send"); if (!b) return;
  const stop = running() && !$("text").value.trim();
  if (b.classList.contains("stopping") !== stop) {
    b.classList.toggle("stopping", stop);
    b.innerHTML = stop ? I.stop : I.send;
    b.title = stop ? "Остановить генерацию" : "Сгенерировать (Enter)";
  }
  b.disabled = !stop && !(S.model || {}).installed;
}
async function stopAll() {
  const live = ((sess && sess.items) || []).filter(g => g.status === "running" || g.status === "queued");
  for (const g of live.reverse()) {                // queued first, the running one last
    const r = await api("/api/stop", { gen: g.id });
    if (!r.ok && live.length === 1) toast(r.error);
  }
  toast(live.length > 1 ? "Останавливаю генерации этого чата" : "Останавливаю…");
  poll();
}

/* ---------- actions ---------- */
async function submit(o) {
  const r = await api("/api/generate", Object.assign({ session: cur, edit_of: null, where }, o));
  if (!r.ok) { toast(r.error || "Не получилось"); return false; }
  const first = !cur;
  cur = r.session; S = Object.assign(S, r);
  await loadSession();
  if (first) setLayout(true);
  renderList(); renderFeed();
  const box = $("feed"); box.scrollTop = box.scrollHeight;
  poll();
  return true;
}
async function submitEdit(body) {
  const r = await api("/api/edit", Object.assign({ session: cur }, body));
  if (!r.ok) { toast(r.error || "Не получилось"); return false; }
  cur = r.session; S = Object.assign(S, r);
  await loadSession(); setLayout(true);
  targetOff = false; target = null; syncTarget();
  renderList(); renderFeed(); renderRefs(); renderOpts();
  const box = $("feed"); box.scrollTop = box.scrollHeight;
  poll();
  return true;
}
function againEdit(g) {
  const e = g.edit;
  submitEdit({ source: e.source, text: e.text, composite: e.composite, mode: e.mode, refs: (g.refs || []).slice(1), seed: "",
               regions: (e.regions || []).map(r => ({ kind: r.kind, box: r.box, text: r.text, label: r.label, ref: r.ref, mask_path: r.mask })) });
}
async function go(e) {
  e && e.preventDefault();
  const t = $("text"), prompt = t.value.trim();
  if (!prompt && running()) { stopAll(); return; }
  if (!prompt) { t.focus(); return; }
  if (!(S.model || {}).installed) { toast("Модель FLUX ещё не скачана"); return; }
  if (target) {                                    // a follow-up in the chat = an edit of the target picture
    const ok = await submitEdit({ source: target.path, text: prompt, refs, n: nImg, seed: $("seed").value.trim(),
                                  upsample: !!(upsample && S.upsampler), edit_of: { gen: target.gen, k: target.k, path: target.path } });
    if (ok) { t.value = ""; refs = []; autosize(); renderRefs(); }
    return;
  }
  const ok = await submit({ prompt, refs, preset, n: nImg, seed: $("seed").value.trim(), upsample: !!(upsample && S.upsampler), edit_of: editOf });
  if (ok) { t.value = ""; refs = []; editOf = null; if (preset === "ref") preset = S.settings.preset || "1:1"; autosize(); renderRefs(); renderOpts(); }
}
async function openSession(id) {
  cur = id; editOf = null; target = null; targetOff = false;
  await loadSession();
  $("feed").dataset.sig = "";
  renderList(); renderFeed();
  const box = $("feed"); box.scrollTop = box.scrollHeight;
  poll();
}
function newSession() {
  cur = null; sess = null; refs = []; editOf = null; target = null; targetOff = false;
  $("feed").innerHTML = ""; $("feed").dataset.sig = "";
  setLayout(false); renderRefs(); renderList();
  setTimeout(() => $("text").focus(), 60);
}
let ibarUpd = () => {};
function autosize() { const t = $("text"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 180) + "px"; t.classList.toggle("scroll", t.scrollHeight > 182); ibarUpd(); }

/* ---------- settings row: IMG API for the Windows VM (token, address, regenerate) ---------- */
let vmShown = false, vmTok = "", vmT = 0;
async function vmRefresh() {
  const el = document.getElementById("set-imgapi"); if (!el) return;
  let r; try { r = await api("/api/vmapi"); } catch { return; }
  if (!r || !r.ok) return;
  vmTok = r.token;
  const st = !r.enabled ? "выключен" : r.listening ? "слушает только сеть Parallels" : (r.error || "ждёт сеть Parallels");
  document.getElementById("set-imgapi-url").textContent = (r.url || `http://10.211.55.x:${r.port}`) + " · " + st;
  document.getElementById("set-imgapi-tok").textContent = vmShown ? r.token : r.token.slice(0, 9) + "•".repeat(14);
  document.getElementById("set-imgapi-show").textContent = vmShown ? "Скрыть" : "Показать";
  document.getElementById("set-imgapi-on").textContent = r.enabled ? "Выключить" : "Включить";
  document.getElementById("set-imgapi-on").dataset.on = r.enabled ? "1" : "";
  document.getElementById("set-imgapi-last").textContent = r.last_request ? "Последний запрос из VM: " + VG.fmtWhen(r.last_request) : "Папка клиента в Windows: " + r.folder_win;
}
function initVmApi() {
  const el = document.getElementById("set-imgapi"); if (!el) return;
  new MutationObserver(() => { clearInterval(vmT); if (!document.getElementById("settings").classList.contains("hidden")) { vmShown = false; vmRefresh(); vmT = setInterval(vmRefresh, 4000); } })
    .observe(document.getElementById("settings"), { attributes: true, attributeFilter: ["class"] });
  document.getElementById("set-imgapi-show").onclick = () => { vmShown = !vmShown; vmRefresh(); };
  document.getElementById("set-imgapi-copy").onclick = () => { VG.copy(vmTok); VG.toast("Токен скопирован"); };
  document.getElementById("set-imgapi-on").onclick = async (e) => { await api("/api/vmapi/enable", { enabled: !e.target.dataset.on }); vmRefresh(); };
  const rg = document.getElementById("set-imgapi-regen");
  rg.onclick = async () => {
    if (!rg.dataset.sure) { rg.dataset.sure = "1"; rg.textContent = "Точно?"; setTimeout(() => { delete rg.dataset.sure; rg.textContent = "Новый токен"; }, 4000); return; }
    delete rg.dataset.sure; rg.textContent = "Новый токен";
    await api("/api/vmapi/regenerate", {}); vmShown = true; vmRefresh(); VG.toast("Новый токен — старый больше не работает");
  };
}

function init() {
  initVmApi();
  const t = $("text");
  ibarUpd = VG.ibar($("form"), t);
  t.addEventListener("input", autosize);
  t.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); go(); } });
  t.addEventListener("input", renderSend);
  VG.bindImagePaste(t, addRefs);
  $("form").onsubmit = go;
  $("plus").onclick = pickRefs;
  $("refs").onclick = (e) => {
    const tb = e.target.closest("[data-t]");
    if (tb) { if (tb.dataset.t === "x") setTarget(null); else openEditor(target.path, { gen: target.gen, k: target.k }); return; }
    const b = e.target.closest("[data-i]"); if (b) { refs.splice(+b.dataset.i, 1); if (!refs.length) editOf = null; addRefs([]); } };
  $("new").onclick = newSession;
  $("size").onclick = sizeMenu;
  $("n").onclick = nMenu;
  $("up").onclick = () => { upsample = !upsample; renderOpts(); };
  $("where").onclick = whereMenu;
  $("seed").addEventListener("input", (e) => { e.target.value = e.target.value.replace(/\D+/g, "").slice(0, 10); });
  $("seed").addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") { e.preventDefault(); go(); } });
  document.addEventListener("mousedown", (e) => { if (menuFor && !e.target.closest("#img-menu") && !e.target.closest(".cc-opt") && e.button === 0) closeMenu(); });
  $("panel").addEventListener("contextmenu", (e) => e.preventDefault());
  window.addEventListener("resize", closeMenu);
  renderRefs();
}
async function onKey(e) {
  if (VG.imgEditor && VG.imgEditor.isOpen()) { VG.imgEditor.onKey(e); return; }
  const t = $("text");
  if (e.metaKey && document.activeElement === t && window.pywebview) {
    if (e.key === "v" || e.key === "м") {
      e.preventDefault();
      VG.pasteInto(t, addRefs, autosize);           // a copied image / Finder files -> references
    } else if (e.key === "a" || e.key === "ф") { e.preventDefault(); t.select(); }
    return;
  }
  if (e.metaKey && (e.key === "n" || e.key === "т")) { e.preventDefault(); newSession(); return; }
  const tag = document.activeElement?.tagName;
  if (document.activeElement !== t && tag !== "INPUT" && tag !== "TEXTAREA" && !e.metaKey && !e.ctrlKey && e.key.length === 1
      && document.getElementById("settings").classList.contains("hidden")) t.focus();
}

VG.modes.img = {
  init, onKey, togglePanel, setPanel,
  onShow() {
    shown = true; setPanel(false);
    document.getElementById("aiLabel").textContent = "IMG";
    loadState().then(() => (cur ? openSession(cur) : poll()));
    setTimeout(() => $("text").focus(), 120);
  },
  onHide() { shown = false; closeMenu(); clearTimeout(pollT); document.body.classList.remove("cc-panel-open"); },
  onEscape() { if (VG.imgEditor && VG.imgEditor.isOpen()) return VG.imgEditor.onEscape(); if (menuFor) { closeMenu(); return true; } return false; },
  acceptsImages: true,                          // Safari / web images and pasted images arrive as paths (app.js)
  onDrop(paths) { if (VG.imgEditor && VG.imgEditor.isOpen() && VG.imgEditor.onDrop(paths)) return; addRefs(paths); },
  submitEdit, openEditor: (p, from) => openEditor(p, from),
};
function openEditor(path, from) {
  if (!VG.imgEditor) { toast("Редактор не загрузился"); return; }
  closeMenu();
  VG.imgEditor.open(path, { from, session: cur, submit: (body) => submitEdit(Object.assign({ edit_of: Object.assign({ path }, from || {}) }, body)) });
}
})();
