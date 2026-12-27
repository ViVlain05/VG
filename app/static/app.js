/* VG shell: two hover-group buttons — AI (CC / LAI / …) and tools (VD / VE / GM / VS) with a spring pill, view transitions,
   per-mode history drawer, settings gear, toast, drop routing. */
(() => {
/* Top bar (Dima, 2026-12-25): SP │ DISK │ AI │ VE │ Ещё — the AI in the middle, a line between all sections.
   VE = monitoring + downloads in one line (VD is its result screen); «Ещё» = a menu of all other tools by full name. */
const SECT = { tg: ["tg"], web: ["web"], sp: ["sp"], dk: ["dk"], ve: ["ve", "vd"], more: ["gm", "vc", "vs", "up", "img", "tr"] };   // SP = the board
const FULL = { gm: "Расшифровка", vc: "Чистый голос", vs: "Перевод голоса", up: "Увеличение фото", img: "Картинки", tr: "Переводчик" };
const ORDER = ["tg", "web", "sp", "dk", "cc", "ve", "vd", "gm", "vc", "vs", "up", "img", "tr"]
  .filter(k => document.getElementById("view-" + k));                        // left → right, used for the slide direction
const KEYS = { "1": "ve", "2": "ve", "3": "gm", "4": "vs", "5": "cc", "6": "vc", "7": "tr", "9": "img" };
const KEEP = { vd: "Ссылки и превью хранятся 3 месяца, даже если файл удалён", gm: "Текст и SRT хранятся 3 месяца", vs: "Хранится неделю · сами файлы не копируются",
  ve: "Только пути к папкам проектов · удалишь папку — пропадёт и отсюда", vc: "Очищенные файлы VC · сами файлы остаются на месте" };
const NAMES = { tg: "TG", web: "WEB", sp: "SP", dk: "DISK", vs: "VS", vd: "VD", gm: "GM", ve: "VE", vc: "VC", cc: "CC", img: "IMG", tr: "TR" };
const SUB = { vd: "загрузка", gm: "GM · расшифровка", vs: "VS · перевод" };
const tabOf = (m) => (m === "cc" ? "ai" : Object.keys(SECT).find(s => SECT[s].includes(m)) || "ve");
const $ = (id) => document.getElementById(id);
const DEF_MODES = { tg: false, web: false, sp: true, dk: true, cc: true, img: true, vd: true, ve: true, vc: false, gm: true, vs: true, tr: true };
const MMETA = {
  tg: { name: "TG", title: "Telegram внутри VG — перетаскивай картинки на доску" },
  web: { name: "WEB", title: "Браузер внутри VG — искать и перетаскивать на доску" },
  sp: { name: "SP", title: "Доска — идеи, контент-план, материалы (как Miro)" },
  dk: { name: "DISK", title: "Диски: сервер, Яндекс, Google" },
  cc: { name: "CC / LAI", title: "Claude Code и локальная модель на Mac" },
  img: { name: "IMG", title: "Картинки FLUX на этом Mac" },
  vd: { name: "VD", title: "Загрузка видео" },
  ve: { name: "VE", title: "Монтаж" },
  vc: { name: "VC", title: "Voice Cleaner — чистый голос для подкаста" },
  gm: { name: "GM", title: "Расшифровка GigaAM" },
  vs: { name: "VS", title: "Перевод голоса" },
  tr: { name: "TR", title: "Переводчик RU ↔ EN (текст и фото)" },
};

// «lite» (2026-12-07): Windows (WebView2 pays a lot for blur) and weaker machines — no animated / backdrop blur
const LITE = /Windows/i.test(navigator.userAgent) || (navigator.hardwareConcurrency || 8) <= 4 || (navigator.deviceMemory || 8) <= 4
  || matchMedia("(prefers-reduced-motion: reduce)").matches;
if (LITE) document.documentElement.classList.add("lite");
const VG = window.VG = {
  lite: LITE,
  mode: "cc", modes: {}, $,                              // the app opens on the AI chat (the first AI by priority, see cc.py default_engine())
  esc: (s) => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c])),
  async api(path, body) {
    const r = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return r.json();
  },
  toast(text) {
    const t = $("toast"); t.textContent = text; t.classList.add("show");
    clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), 2600);
  },
  fmtSize(b) {
    if (!b) return "";
    if (b >= 1e9) return (b / 1e9).toFixed(2).replace(".", ",") + " ГБ";
    if (b >= 1e6) return Math.round(b / 1e6) + " МБ";
    return Math.max(1, Math.round(b / 1e3)) + " КБ";
  },
  fmtClock(s) {
    if (s == null || !isFinite(s)) return "";
    s = Math.max(0, Math.round(s)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), ss = s % 60;
    return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(ss).padStart(2, "0");
  },
  fmtWhen(ts) {
    if (!ts) return "";
    return new Date(ts * 1000).toLocaleString("ru-RU", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }).replace(" г.", "");
  },
  icon: {
    copy: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="12" height="12" rx="2.5"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/></svg>',
    link: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4"/></svg>',
    again: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11M7 10l5 5 5-5M5 20h14"/></svg>',
    del: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>',
    finder: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>',
    srt: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="M7 15h4M13 15h4M7 11h10"/></svg>',
    film: '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="5" width="18" height="14" rx="3"/><path d="M10 9.5v5l4-2.5z" fill="currentColor"/></svg>',
  },
  copy(text) {
    if (window.pywebview?.api?.copy) window.pywebview.api.copy(text);
    else navigator.clipboard?.writeText(text);
    VG.toast("Ссылка скопирована");
  },
};

/* ---------- spring pill (position and width follow the active tab) ---------- */
const pill = $("pill");
let px = 0, pv = 0, tx = 0, pw = 100, wv = 0, tw = 100, raf = 0, last = 0;
function tabBtn() { return document.querySelector(`.modes .m[data-tab="${tabOf(VG.mode)}"]`); }
function pillStep(t) {
  const dt = Math.min(0.032, (t - (last || t)) / 1000 || 0.016); last = t;
  const k = 520, c = 34;
  pv += (k * (tx - px) - c * pv) * dt; px += pv * dt;
  wv += (k * (tw - pw) - c * wv) * dt; pw += wv * dt;
  const stretch = 1 + Math.min(Math.abs(pv) / 2600, 0.24) * 100 / Math.max(pw, 60), squash = 1 - Math.min(Math.abs(pv) / 9000, 0.06);
  pill.style.width = pw + "px";
  pill.style.transform = `translateX(${px}px) scale(${stretch}, ${squash})`;
  if (Math.abs(tx - px) < 0.25 && Math.abs(pv) < 4 && Math.abs(tw - pw) < 0.25 && Math.abs(wv) < 4) {
    px = tx; pv = 0; pw = tw; wv = 0; pill.style.width = pw + "px"; pill.style.transform = `translateX(${px}px)`; raf = 0; last = 0; return;
  }
  raf = requestAnimationFrame(pillStep);
}
function movePill(instant) {
  const b = tabBtn(); tx = b ? b.offsetLeft : 0; tw = b ? b.offsetWidth : 100;
  if (instant) { px = tx; pv = 0; pw = tw; wv = 0; pill.style.width = pw + "px"; pill.style.transform = `translateX(${px}px)`; return; }
  if (!raf) raf = requestAnimationFrame(pillStep);
}
/* the tools of a section that exist here and are on, in the user's order (Settings → Персонализация) */
VG.sectTools = (s) => SECT[s].filter(k => ORDER.includes(k) && VG.prefs.on(k))
  .sort((a, b) => rankIn(s, a) - rankIn(s, b));
const PHOTO = ["up", "img"];               // «Ещё»: audio, photo (each in its own order from the settings), the translator last
function rankIn(s, k) {
  if (s !== "more") return VG.prefs.rank(s, k);
  return k === "tr" ? 1000 : PHOTO.includes(k) ? 500 + VG.prefs.rank("ph", k) : VG.prefs.rank("ad", k);
}
const secCur = {};                         // the tool each section opens: the last one used (kept across starts)
try { Object.assign(secCur, JSON.parse(localStorage.getItem("vg.secCur") || "{}")); } catch {}
function secTarget(s) {
  const list = VG.sectTools(s);
  if (s === "ve")                          // back to the download card if one is open, else VE's line
    return list.includes("ve") && !(secCur.ve === "vd" && VG.modes.vd?.hasCard?.()) ? "ve" : list[list.includes("vd") ? list.indexOf("vd") : 0];
  return list.includes(secCur[s]) ? secCur[s] : list[0];
}
function syncTabs() {
  const m = VG.mode, s = tabOf(m);
  if (s !== "ai" && secCur[s] !== m) {
    secCur[s] = m;
    try { localStorage.setItem("vg.secCur", JSON.stringify(secCur)); } catch {}
  }
  $("aiTab").classList.toggle("hidden", !VG.prefs.on("cc"));
  for (const k of Object.keys(SECT)) {
    const b = $(k + "Tab"), t = secTarget(k);
    b.classList.toggle("hidden", !t); if (t) b.dataset.mode = t;
  }
  let before = false;                      // a line stands before every visible section except the first
  document.querySelectorAll(".modes .m").forEach(b => {
    const shown = !b.classList.contains("hidden"), sep = b.previousElementSibling;
    if (sep?.classList.contains("msep")) sep.classList.toggle("hidden", !shown || !before);
    before = before || shown;
  });
  document.querySelectorAll(".modes .m").forEach(b => b.classList.toggle("on", b.dataset.tab === s));
  Object.values(GROUPS).forEach(g => g.sub.classList.contains("open") && g.render());
  ORDER.forEach(k => document.body.classList.toggle("mode-" + k, k === m));   // CC: orange accents
}

/* ---------- hover groups: two top-bar buttons, each labelled with its group's selected mode; hovering always lists ALL
   modes of the group in a fixed order (the selected one highlighted). Tools = VD · VE · GM · VS (VD after every start,
   not remembered). AI = CC · LAI · (Codex …) — registered by cc.js from the installed engines. ---------- */
const GROUPS = {};
VG.group = function (name, g) {           // g: {tab, sub, items() -> [{k, b, small, title, on, off, busy}], pick(k)}
  GROUPS[name] = g;
  let t = 0;
  const place = () => {
    if (!g.sub.classList.contains("names")) { g.sub.style.left = g.tab.offsetLeft + "px"; g.sub.style.width = g.tab.offsetWidth + "px"; return; }
    // full-name menus: as wide as the words, centred under their button (never past the bar's left edge)
    g.sub.style.minWidth = g.tab.offsetWidth + "px";
    if (g.sub.classList.contains("tiles")) g.sub.style.setProperty("--cols", Math.max(1, Math.ceil(g.sub.children.length / 2)));      // two rows
    const bar = g.sub.offsetParent?.getBoundingClientRect().left || 0, w = g.sub.offsetWidth;
    g.sub.style.left = Math.max(12 - bar, Math.min(innerWidth - 12 - w - bar, g.tab.offsetLeft + g.tab.offsetWidth / 2 - w / 2)) + "px";
  };
  g.render = () => {
    g.sub.innerHTML = g.items().map(i =>
      `<button class="sm${i.on ? " on" : ""}${i.off ? " off" : ""}${i.busy ? " busy" : ""}" data-k="${i.k}" role="menuitem" title="${VG.esc(i.title || "")}">${i.icon || ""}<b>${VG.esc(i.b)}</b>${i.small ? `<small>${VG.esc(i.small)}</small>` : ""}<i class="dot"></i></button>`).join("");
  };
  g.open = (open) => {
    clearTimeout(t);
    if (!open) { t = setTimeout(() => g.sub.classList.remove("open"), 160); return; }
    if (!g.sub.classList.contains("open")) g.render();
    if (!g.sub.children.length) return;
    place(); g.sub.classList.add("open");
  };
  g.close = () => { clearTimeout(t); g.sub.classList.remove("open"); };
  [g.tab, g.sub].forEach(el => { el.addEventListener("mouseenter", () => g.open(true)); el.addEventListener("mouseleave", () => g.open(false)); });
  g.sub.addEventListener("click", (e) => {
    const b = e.target.closest(".sm"); if (!b || b.classList.contains("off")) return;
    g.close(); g.pick(b.dataset.k);
  });
  window.addEventListener("resize", place);
};
const TI = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
const TILE = {
  gm: TI('<path d="M6 3.5h8l4 4v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-15a1 1 0 0 1 1-1z"/><path d="M13.5 3.5V8H18M8.5 12h6M8.5 15.5h4"/>'),
  vc: TI('<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M18.5 11a6.5 6.5 0 0 1-13 0M12 17.5V21"/>'),
  vs: TI('<path d="M4 9.5v5h3.5L12 18V6L7.5 9.5z"/><path d="M15.5 9a4 4 0 0 1 0 6M18 6.5a7.5 7.5 0 0 1 0 11"/>'),
  up: TI('<path d="M14 4h6v6M20 4l-6.5 6.5M10 20H4v-6M4 20l6.5-6.5"/>'),
  img: TI('<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><circle cx="9" cy="10" r="1.6"/><path d="M4 17l5-4.5 3.5 3L16 12l4.5 4"/>'),
  tr: TI('<path d="M3.5 6h10M8.5 4v2M11.5 6c-.8 3.6-3.4 6.4-7 8M5.500 9c1 2.200 3 4 5.500 5"/><path d="M12 20l4-9.500 4 9.500M13.400 17h5.200"/>'),
};
const TIPS = { gm: "Расшифровка речи — текст и SRT (⌘3)", vc: "Чистый голос для подкаста (⌘6)",
  vs: "Перевод голоса RU ↔ EN (⌘4)", up: "Увеличение фото", img: "Генерация картинок (⌘9)", tr: "Переводчик RU ↔ EN — текст и фото (⌘7)" };
let busyNow = {};
VG.group("more", {
  tab: $("moreTab"), sub: $("moresub"),
  items: () => VG.sectTools("more").map(k => ({ k, b: FULL[k], icon: TILE[k], title: TIPS[k], on: k === VG.mode, busy: !!busyNow[k] })),
  pick: (k) => VG.switchMode(k),
});

/* ---------- mode switching ---------- */
const view = (m) => $("view-" + m);
VG.switchMode = function (m) {
  if (!ORDER.includes(m) || m === VG.mode || !VG.prefs.on(m)) return;
  const from = VG.mode, dir = ORDER.indexOf(m) > ORDER.indexOf(from) ? 1 : -1;
  const out = view(from), inn = view(m);
  VG.modes[from]?.onHide?.();
  if ((m === "cc" || m === "img") && VG.drawerOpen()) VG.openDrawer(false);   // CC / IMG have their own side panel   // CC has its own side panel instead of the drawer
  VG.mode = m;
  syncTabs();
  movePill(false);
  ORDER.forEach(k => { if (k !== m && k !== from) { view(k).getAnimations().forEach(a => a.cancel()); view(k).classList.remove("active", "leaving"); } });
  inn.getAnimations().forEach(a => a.cancel());
  inn.classList.remove("leaving"); inn.classList.add("active");
  out.getAnimations().forEach(a => a.cancel());
  out.classList.add("leaving");
  const D = 64;
  // Lag fix (2026-12-07): a full-screen blur re-rasterizes both views every frame — on Windows / weaker GPUs the
  // switch stuttered. «Lite» machines get the same move with opacity + transform only (compositor-only, cheap).
  const B = (px) => VG.lite ? {} : { filter: `blur(${px}px)` };
  const a1 = out.animate([
    { opacity: 1, transform: "none", ...B(0) },
    { opacity: 0, transform: `translateX(${-dir * D}px) scale(.975)`, ...B(10) }
  ], { duration: 300, easing: "cubic-bezier(.4,0,.7,.2)", fill: "forwards" });
  a1.onfinish = () => { if (VG.mode !== from) { out.classList.remove("active", "leaving"); } a1.cancel(); };
  inn.animate([
    { opacity: 0, transform: `translateX(${dir * D}px) scale(.975)`, ...B(10) },
    { opacity: 1, transform: "none", ...B(0) }
  ], { duration: 560, delay: 90, easing: "cubic-bezier(.16,1,.3,1)", fill: "backwards" });
  VG.modes[m]?.onShow?.();
  syncDrawer(true);
};
document.addEventListener("pointerdown", (e) => { if (!e.target.closest?.("#moreTab, #moresub")) GROUPS.more.close(); });
document.querySelectorAll(".modes .m").forEach(b => b.addEventListener("click", () => {
  if (b.id === "moreTab") return GROUPS.more.open(true);      // only the menu: the person picks the tool there
  Object.values(GROUPS).forEach(g => g.tab === b && g.close());
  if (b.id === "aiTab" && VG.modes.cc?.tabClick) return VG.modes.cc.tabClick();
  if (b.id === "veTab" && VG.mode === "vd" && VG.prefs.on("ve")) return VG.switchMode("ve");   // VE again = its line
  VG.switchMode(b.dataset.mode);
}));
window.addEventListener("resize", () => movePill(true));

/* ---------- history drawer (shows only the current mode) ---------- */
VG.drawerOpen = () => $("drawer").classList.contains("open");
function syncDrawer(animated) {
  document.querySelectorAll(".drawer-foot").forEach(f => f.classList.toggle("hidden", f.dataset.for !== VG.mode));
  if (!VG.drawerOpen()) return;
  const h = $("history");
  if (animated) { h.classList.add("swap"); setTimeout(() => { VG.refreshHistory().then(() => h.classList.remove("swap")); }, 160); }
  else VG.refreshHistory();
}
VG.refreshHistory = async function () {
  const mode = VG.mode;
  let data; try { data = await VG.api(`/api/history/${mode}`); } catch { return; }
  if (mode !== VG.mode) return;
  VG.modes[mode].renderHistory($("history"), data.items || []);
};
VG.deleteHistory = async (id) => { await VG.api(`/api/history/${VG.mode}/${encodeURIComponent(id)}/delete`, {}); VG.refreshHistory(); };
VG.openDrawer = function (open) {
  $("drawer").classList.toggle("open", open); $("scrim").classList.toggle("open", open);
  document.body.classList.toggle("drawer-open", open);
  if (open) { syncDrawer(false); VG.modes[VG.mode]?.onDrawer?.(); }
};
$("menuBtn").onclick = () => (VG.mode === "cc" ? VG.modes.cc.togglePanel() : VG.mode === "img" ? VG.modes.img.togglePanel() : VG.openDrawer(!VG.drawerOpen()));
$("gearBtn").onclick = () => VG.openSettings();
$("scrim").onclick = () => VG.openDrawer(false);
$("clearHist").onclick = async () => {
  if (!confirm(`Очистить историю ${NAMES[VG.mode]}? Сами файлы останутся на месте.`)) return;
  await VG.api(`/api/history/${VG.mode}/clear`, {}); VG.refreshHistory();
};

/* ---------- activity dots ---------- */
async function activity() {
  try {
    const a = await VG.api("/api/activity");
    for (const s of Object.keys(SECT)) $(s + "Tab").classList.toggle("busy", SECT[s].some(k => !!a[k]));
    $("aiTab").classList.toggle("busy", !!a.cc);
    busyNow = a;
    document.querySelectorAll("#moresub .sm").forEach(b => b.classList.toggle("busy", !!a[b.dataset.k]));
  } catch {}
}

/* ---------- drag & drop: routed to the current mode ---------- */
window.onNativeDrop = (paths) => {
  VG.nativeDropAt = Date.now();
  const upd = paths.find(p => /\.vgupdate$/i.test(p) || /(^|[\\/])VG[^\\/]*\.exe$/i.test(p));   // update file / new VG exe
  if (upd) { VG.update.fromFile(upd); return; }
  const mod = VG.fb?.open ? VG.fb : VG.modes[VG.mode];
  if (mod?.onDrop) mod.onDrop(paths);
  else VG.toast("Файлы кидай в VS (перевод) или GM (расшифровка)");
};
const dropMode = () => (VG.fb?.open ? VG.fb : VG.modes[VG.mode]);      // the feedback sheet takes files while it is open
document.addEventListener("dragover", e => { e.preventDefault(); dropMode()?.onDragOver?.(true); });
document.addEventListener("dragenter", e => { e.preventDefault(); dropMode()?.onDragOver?.(true); });
document.addEventListener("dragleave", e => { if (!e.relatedTarget) dropMode()?.onDragOver?.(false); });
/* Images without a file path (HIV-14): an image dragged out of Safari / a web page (URL or <img> in the drag data, or a
   File object) or pasted from the clipboard -> saved by /api/drop/* -> handed to the mode like a Finder drop. */
const IMG_URL_RE = /^(https?:\/\/|data:image\/)/i;
function dropUrls(uri, html, plain) {
  const out = [];
  (uri || "").split(/\r?\n/).forEach(l => { l = l.trim(); if (l && !l.startsWith("#") && IMG_URL_RE.test(l)) out.push(l); });
  if (html) {
    try {
      const d = new DOMParser().parseFromString(html, "text/html");
      d.querySelectorAll("img[src]").forEach(i => { const u = i.getAttribute("src"); if (u && IMG_URL_RE.test(u) && !out.includes(u)) out.unshift(u); });
    } catch {}
  }
  if (!out.length && plain && IMG_URL_RE.test(plain.trim())) out.push(plain.trim().split(/\s/)[0]);
  return out;
}
async function fileToPath(f) {
  const data = await new Promise((res, rej) => { const fr = new FileReader(); fr.onload = () => res(fr.result); fr.onerror = rej; fr.readAsDataURL(f); });
  const r = await VG.api("/api/drop/upload", { name: f.name || "image", data });
  if (!r.ok) throw new Error(r.error || "Не получилось");
  return r.path;
}
VG.imagesToPaths = async (files, urls) => {
  const paths = [];
  for (const f of files || []) {
    if (!/^image\//.test(f.type || "")) continue;
    try { paths.push(await fileToPath(f)); } catch (err) { VG.toast(String(err.message || err)); }
  }
  if (!paths.length) {
    for (const u of (urls || []).slice(0, 4)) {
      try {
        const r = await VG.api("/api/drop/fetch", { url: u });
        if (r.ok) { paths.push(r.path); break; }
        VG.lastDropError = r.error;
      } catch (err) { VG.lastDropError = String(err); }
    }
    if (!paths.length && (urls || []).length) VG.toast(VG.lastDropError || "Картинку не получилось забрать со страницы");
  }
  return paths;
};
/* Cmd+V in a chat textarea of the app: files / a copied image become attachments, otherwise plain text is inserted. */
VG.pasteInto = async (t, onFiles, after) => {
  const a = window.pywebview?.api || {};
  let r = null;
  try { r = a.paste_any ? await a.paste_any() : { text: await a.paste() }; } catch { r = { text: "" }; }
  if (r && r.files && r.files.length && onFiles) { onFiles(r.files); return; }
  const txt = (r && r.text) || "";
  const st = t.selectionStart, en = t.selectionEnd;
  t.value = t.value.slice(0, st) + txt + t.value.slice(en);
  t.selectionStart = t.selectionEnd = st + txt.length;
  after && after();
};
/* paste event (browser / when the native shortcut is not used): image files in the clipboard */
VG.bindImagePaste = (t, onFiles) => t.addEventListener("paste", async (e) => {
  const fs = [...(e.clipboardData?.files || [])].filter(f => /^image\//.test(f.type));
  if (!fs.length) return;
  e.preventDefault();
  const paths = await VG.imagesToPaths(fs, []);
  if (paths.length) onFiles(paths);
});
document.addEventListener("drop", e => {
  const mod = dropMode();
  e.preventDefault(); mod?.onDragOver?.(false);
  if (mod?.acceptsImages && mod.onDrop) {
    const dt = e.dataTransfer, t0 = Date.now();
    const files = [...(dt?.files || [])];
    const urls = dt ? dropUrls(dt.getData("text/uri-list"), dt.getData("text/html"), dt.getData("text/plain")) : [];
    if (!files.length && !urls.length) return;
    VG.lastWebDrop = { files, urls, t: Date.now() };      // TR: a Safari picture whose native path isn't written yet
    setTimeout(async () => {
      if (window.pywebview && (VG.nativeDropAt || 0) >= t0) return;   // Finder files: the native drop brought real paths
      const paths = await VG.imagesToPaths(files, urls);
      if (paths.length) mod.onDrop(paths);
      else if (files.length && !urls.length && !files.some(f => /^image\//.test(f.type || ""))) VG.toast("Перетащи файл из Finder или картинку");
    }, window.pywebview ? 600 : 0);
    return;
  }
  if (mod?.onBrowserDrop) mod.onBrowserDrop(e);
  else if (VG.mode === "vd") {
    const txt = e.dataTransfer?.getData("text/uri-list") || e.dataTransfer?.getData("text/plain");
    if (txt && /^https?:\/\//.test(txt.trim())) mod?.useUrl?.(txt.trim().split("\n")[0]);
  }
});

/* ---------- keys ---------- */
document.addEventListener("keydown", (e) => {
  // Esc never leaves macOS full screen (Dima, 2026-12-16): an Esc the page doesn't take goes up to the window as
  // cancelOperation: and AppKit exits full screen. Marking it handled keeps it inside VG; our own Esc handlers still run.
  if (e.key === "Escape" && !e.isComposing) e.preventDefault();
  if (VG.fb?.open) { VG.fb.key(e); return; }
  if (e.metaKey && KEYS[e.key]) { e.preventDefault(); if (VG.prefs.on(KEYS[e.key])) VG.switchMode(KEYS[e.key]); return; }
  if (e.metaKey && e.key === ",") { e.preventDefault(); VG.openSettings(); return; }
  if (e.metaKey && !e.altKey && ["=", "+", "-", "_", "0"].includes(e.key)) {          // interface scale
    e.preventDefault(); if (e.key === "0") { VG.prefs.zoom = 110; VG.prefs.stepZoom(-1); } else VG.prefs.stepZoom(e.key === "-" || e.key === "_" ? -1 : 1); return;
  }
  if (e.key === "Escape") {
    if (!$("prefs-ask").classList.contains("hidden")) { $("prefs-ask").classList.add("hidden"); return; }
    if (!$("givem").classList.contains("hidden")) { $("give-close").click(); return; }
    if (!$("settings").classList.contains("hidden")) { $("settings").classList.add("hidden"); return; }
    if (!$("gm-preview").classList.contains("hidden")) { $("gm-preview").classList.add("hidden"); return; }
    if (VG.drawerOpen()) { VG.openDrawer(false); return; }
    if (VG.mode === "cc" && VG.modes.cc?.onEscape?.()) return;
    if (VG.mode === "img" && VG.modes.img?.onEscape?.()) return;
  }
  VG.modes[VG.mode]?.onKey?.(e);
}, true);

/* ---------- input bars (VD / VE / CC): the grey Enter key shows up only when there is text ---------- */
VG.ibar = function (form, field) {
  const upd = () => form.classList.toggle("has-text", !!field.value.trim());
  field.addEventListener("input", upd); upd();
  return upd;
};

VG.boot = async function () {
  await VG.prefs.load();
  document.body.classList.toggle("vd-merged", VG.prefs.on("ve"));   // VD has no line of its own: links go into VE's
  if (!VG.prefs.on(VG.mode)) {
    const next = ORDER.find(k => VG.prefs.on(k));
    if (next) VG.mode = next;
  }
  syncTabs();
  movePill(true);
  requestAnimationFrame(() => movePill(true));
  document.fonts?.ready?.then(() => movePill(true));
  ORDER.forEach(m => VG.modes[m]?.init?.());
  VG.modes[VG.mode].onShow?.();
  syncDrawer(false);
  activity(); setInterval(activity, 2000);
  VG.prefs.watchNeed();
};

/* ---------- app settings (gear): mode visibility + model packs ---------- */
const ACCENTS = [                                          // CC · LAI · IMG accent; values mirror vg.css :root[data-accent]
  ["orange", "Оранжевый", "rgb(217,119,87)"], ["blue", "Синий", "rgb(91,155,245)"], ["green", "Зелёный", "rgb(79,196,138)"],
  ["purple", "Фиолетовый", "rgb(160,124,240)"], ["white", "Белый", "rgb(236,236,236)"],
];
VG.prefs = {
  modes: { ...DEF_MODES },
  models: {},
  accent: document.documentElement.dataset.accent || "orange",   // the server puts the saved accent into the page
  _poll: 0,
  on(m) { return this.modes[m] !== false; },
  applyAccent(a) {
    this.accent = ACCENTS.some(x => x[0] === a) ? a : "orange";
    if (this.accent === "orange") delete document.documentElement.dataset.accent;
    else document.documentElement.dataset.accent = this.accent;
    this.renderAccents();
  },
  renderAccents() {
    const box = $("set-accents"); if (!box) return;
    box.innerHTML = ACCENTS.map(([k, name, c]) =>
      `<button class="${k === this.accent ? "on" : ""}" data-acc="${k}" title="${name}" aria-label="${name}" style="--sw:${c}"></button>`).join("");
    const cur = ACCENTS.find(x => x[0] === this.accent);
    $("set-accentName").textContent = "CC · LAI · IMG — " + (cur ? cur[1].toLowerCase() : "");
    box.querySelectorAll("button").forEach(b => b.onclick = () => this.setAccent(b.dataset.acc));
    $("set-zoom")?.querySelectorAll("button").forEach(b => b.onclick = () => this.stepZoom(+b.dataset.z));
    if ($("set-zoomVal")) $("set-zoomVal").textContent = this.zoom + "%";
  },
  async setAccent(a) {
    const prev = this.accent;
    this.applyAccent(a);                                   // instant; roll back if the save fails
    try {
      const r = await VG.api("/api/prefs", { accent: a });
      if (r && r.ok === false) { this.applyAccent(prev); VG.toast(r.error || "Не сохранилось"); }
    } catch { this.applyAccent(prev); VG.toast("Не сохранилось"); }
  },
  zoom: Math.round(parseFloat(document.documentElement.style.zoom || "1") * 100) || 100,
  applyZoom(z) {
    this.zoom = Math.max(80, Math.min(150, Math.round((+z || 100) / 10) * 10));
    document.documentElement.style.zoom = this.zoom === 100 ? "" : String(this.zoom / 100);
    const v = $("set-zoomVal"); if (v) v.textContent = this.zoom + "%";
    window.dispatchEvent(new Event("resize"));               // pills / fixed scenes re-measure
  },
  stepZoom(d) {
    const z = Math.max(80, Math.min(150, this.zoom + 10 * d));
    if (z === this.zoom) return;
    this.applyZoom(z);
    clearTimeout(this._zt); this._zt = setTimeout(() => VG.api("/api/prefs", { zoom: this.zoom }).catch(() => {}), 400);
  },
  first() { return ORDER.find(k => this.on(k)) || "cc"; },
  async load() {
    try {
      const r = await VG.api("/api/prefs");
      this.take(r);
      if (r && r.accent) this.applyAccent(r.accent);
      if (r && r.zoom) this.applyZoom(r.zoom);
    } catch {}
    return this;
  },
  apply() {
    if (!this.on(VG.mode)) {
      const next = this.first(), from = VG.mode;
      if (next && next !== from) {
        VG.modes[from]?.onHide?.();
        VG.mode = next;
        const out = view(from), inn = view(next);
        out && (out.getAnimations().forEach(a => a.cancel()), out.classList.remove("active", "leaving"));
        inn && (inn.getAnimations().forEach(a => a.cancel()), inn.classList.add("active"));
        VG.modes[next]?.onShow?.();
        syncDrawer(true);
      }
    }
    document.body.classList.toggle("vd-merged", this.on("ve"));
    syncTabs();
    movePill(true);
    Object.values(GROUPS).forEach(g => g.render?.());
    this.watchNeed();
    VG.modes.vc?.syncNeed?.();
  },
  async set(modes) {
    const r = await VG.api("/api/prefs", { modes });
    if (!r.ok && r.error) { VG.toast(r.error); return r; }
    this.modes = { ...DEF_MODES, ...(r.modes || modes) };
    this.take(r);
    this.apply();
    this.render();
    return r;
  },
  async refresh() {
    const r = await VG.api("/api/prefs");
    this.take(r);
    if (r && r.accent) this.applyAccent(r.accent);
    this.render();
    this.watchNeed();
    VG.modes.vc?.syncNeed?.();
    return r;
  },
  fmt(b, hint) {
    if (b && b > 0) return VG.fmtSize(b);
    if (hint) return "около " + VG.fmtSize(hint);
    return "";
  },
  render() {
    const box = $("set-modes"); if (!box) return;
    const onCount = ORDER.filter(k => this.on(k)).length;
    const engRows = () => {           // CC is split into separate AI engines: each one its own mode (Dima, 2026-12-06)
      const E = this.engines || {}, EM = this.enginesMeta || {};
      const onAll = Object.values(E).filter(Boolean).length + ORDER.filter(x => x !== "cc" && this.on(x)).length;
      return ["claude", "lai", "grok", "codex"].filter(e => !this.na.includes(e)).map(e => {
        const on = !!E[e], last = on && onAll === 1, meta = EM[e] || { name: e, title: "" };
        const ln = (this.models.cc || {}).note || "";
        const sub = e === "lai" && ln.startsWith("локальные") ? meta.title + " · " + ln : meta.title;
        return `<div class="mrow" data-e="${e}">
        <label class="tg${last ? " last" : ""}" title="${last ? "Нужен хотя бы один режим" : VG.esc(meta.title)}"><input type="checkbox" data-e="${e}" ${on ? "checked" : ""} ${last ? "disabled" : ""}><i></i></label>
        <div class="mx"><div class="mn">${VG.esc(meta.name)}</div><div class="ms">${VG.esc(sub)}</div><div class="mb"></div></div></div>`;
      }).join("");
    };
    box.innerHTML = ORDER.filter(k => !this.na.includes(k)).map(k => {
      if (k === "cc") return engRows();
      const on = this.on(k), last = on && onCount === 1, meta = MMETA[k] || { name: k, title: "" };
      const m = this.models[k] || {}, job = m.job || {};
      const running = job.state === "running";
      let st = m.status || "";
      let klass = m.installed ? "ok" : (m.managed ? "bad" : "");
      if (job.state === "error" || m.status === "ошибка загрузки") klass = "err";
      const size = this.fmt(m.bytes, m.installed ? 0 : m.bytes_hint);
      const note = m.note ? " · " + m.note : "";
      const line = [st, size, note.replace(/^ · /, "")].filter(Boolean).join(" · ");
      let btns = "";
      if (m.managed) {
        if (running) btns = `<span class="ms">${VG.esc(job.msg || "загрузка…")} · ${Math.round(job.pct || 0)}%</span>`;
        else if (m.installed) btns = `<button class="btn ghost" data-act="rm" data-k="${k}">Удалить модели</button>`;
        else btns = `<button class="btn" data-act="dl" data-k="${k}">Загрузить модели</button>`;
      }
      const bar = running ? `<div class="mbar"><i style="width:${Math.round(job.pct || 0)}%"></i></div>` : "";
      return `<div class="mrow" data-k="${k}">
        <label class="tg${last ? " last" : ""}" title="${last ? "Нужен хотя бы один режим" : VG.esc(meta.title)}"><input type="checkbox" data-k="${k}" ${on ? "checked" : ""} ${last ? "disabled" : ""}><i></i></label>
        <div class="mx"><div class="mn">${VG.esc(meta.name)}</div>
          <div class="ms ${klass}">${VG.esc(line || meta.title)}</div>${bar}
          ${job.state === "error" && job.error ? `<div class="ms err mserr" title="${VG.esc(job.error)}">${VG.esc(String(job.error).slice(0, 220))}</div>` : ""}
          <div class="mb">${btns}</div></div></div>`;
    }).join("");
    box.querySelectorAll(".tg input[data-k]").forEach(inp => inp.addEventListener("change", ev => this.onToggle(ev)));
    box.querySelectorAll(".tg input[data-e]").forEach(inp => inp.addEventListener("change", ev => this.onEngine(ev)));
    box.querySelectorAll("[data-act]").forEach(b => b.addEventListener("click", ev => this.onBtn(ev)));
    $("set-tabVe")?.classList.toggle("hidden", !this.on("ve"));   // the «Монтаж» tab lives only while VE is on
    if (VG.stab && VG.stab.cur === "ve" && !this.on("ve")) VG.stab.set("main");
    VG.order?.render();
    requestAnimationFrame(() => VG.stab?.pill(true));
  },
  async onToggle(ev) {
    const k = ev.target.dataset.k, want = ev.target.checked;
    const next = { ...this.modes, [k]: want };
    if (!Object.values(next).some(Boolean)) { ev.target.checked = true; VG.toast("Нужен хотя бы один режим"); return; }
    const r = await this.set(next);
    if (want && k === "vc" && r && r.vc_needs_models) this.askVc();
  },
  async onEngine(ev) {
    const e = ev.target.dataset.e, want = ev.target.checked;
    const r = await VG.api("/api/prefs", { engines: { [e]: want } });
    if (!r.ok && r.error) { ev.target.checked = !want; VG.toast(r.error); return; }
    this.take(r);
    this.apply();
    this.render();
    VG.modes.cc?.reload?.();
  },
  take(r) {
    if (r && r.modes) this.modes = { ...DEF_MODES, ...r.modes };
    if (r && r.engines) this.engines = r.engines;
    if (r && r.engines_meta) this.enginesMeta = r.engines_meta;
    if (r && r.models) this.models = r.models;
    if (r && r.order) this.order = r.order;
    if (r && r.na) this.na = r.na;
  },
  na: [],                                  // modes this system can't run (Windows: IMG, LAI, VE, VC, VS)
  order: { ai: ["claude", "lai", "grok", "codex"], ad: ["gm", "vc", "vs"], ph: ["up", "img"] },
  rank(g, k) { const i = (this.order[g] || []).indexOf(k === "local" ? "lai" : k); return i < 0 ? 99 : i; },
  async onBtn(ev) {
    const k = ev.currentTarget.dataset.k, act = ev.currentTarget.dataset.act;
    if (act === "dl") return this.install(k);
    if (act === "rm") {
      if (!confirm("Удалить модели VC с этого Mac? Режим останется в настройках — их можно загрузить снова. Другие модели не трогаю.")) return;
      const r = await VG.api("/api/prefs/models/" + k + "/uninstall", {});
      if (!r.ok && r.error) VG.toast(r.error);
      this.models = r.models || this.models;
      this.render(); this.watchNeed(); VG.modes.vc?.syncNeed?.();
    }
  },
  async install(k) {
    $("prefs-ask").classList.add("hidden");
    const r = await VG.api("/api/prefs/models/" + k + "/install", {});
    if (!r.ok && r.error) { VG.toast(r.error); return; }
    this.models = r.models || this.models;
    this.render();
    this.pollJob();
  },
  pollJob() {
    clearInterval(this._poll);
    this._poll = setInterval(async () => {
      try {
        const r = await VG.api("/api/prefs");
        if (r.models) this.models = r.models;
        this.render();
        VG.modes.vc?.syncNeed?.();
        const j = (this.models.vc || {}).job;
        if (!j || j.state !== "running") {
          clearInterval(this._poll);
          if (j && j.state === "error") VG.toast(j.error || "Не получилось загрузить модели VC");
          else if ((this.models.vc || {}).installed) VG.toast("Модели VC установлены");
        }
      } catch {}
    }, 700);
  },
  askVc() {
    $("prefs-ask").classList.remove("hidden");
  },
  watchNeed() {
    const vc = this.models.vc || {};
    const j = vc.job;
    if (j && j.state === "running" && !this._poll) this.pollJob();
  },
};

/* ---------- voice input for every mode (VE, CC, VD). Mac: the VG Mic helper records, the backend transcribes.
   Windows: the window (WebView2) records itself and uploads the audio (2026-12-08: CC / VD only had the Mac path,
   so on Windows they always said «Голосовой ввод здесь пока не работает»). ---------- */
VG.voice = {
  web: null,
  async start() {
    const r = await VG.api("/ve/api/mic/start", { web: !!navigator.mediaDevices?.getUserMedia && !!window.MediaRecorder });
    if (!r.ok) return r;
    this.web = null;
    if (r.web) {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
        const type = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus"].find(t => window.MediaRecorder?.isTypeSupported?.(t)) || "";
        const mr = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
        const chunks = [];
        mr.ondataavailable = (e) => { if (e.data && e.data.size) chunks.push(e.data); };
        mr.start(250);
        this.web = { mr, stream, chunks };
      } catch (err) {
        const n = (err && err.name) || "";
        return { ok: false, error: n === "NotFoundError" ? "Микрофон не найден — подключи его и попробуй ещё раз"
          : n === "NotReadableError" ? "Микрофон занят другой программой"
          : "Нет доступа к микрофону: Параметры Windows → Конфиденциальность → Микрофон → разреши классическим приложениям" };
      }
    }
    return { ok: true };
  },
  _blob(w) {
    return new Promise((res) => {
      const done = () => { w.stream.getTracks().forEach(t => t.stop()); res(new Blob(w.chunks, { type: w.mr.mimeType || "audio/webm" })); };
      if (w.mr.state === "inactive") return done();
      w.mr.onstop = done; w.mr.stop();
    });
  },
  async stop() {                    // -> {ok, text} | {ok:false, error}
    const w = this.web; this.web = null;
    try {
      if (!w) return await VG.api("/ve/api/mic/stop", {});
      const blob = await this._blob(w);
      return await fetch("/ve/api/mic/upload", { method: "POST", headers: { "Content-Type": blob.type || "audio/webm" }, body: blob }).then(x => x.json());
    } catch (e) { return { ok: false, error: "Не получилось расшифровать: " + (e.message || e) }; }
  },
  cancel() {
    const w = this.web; this.web = null;
    if (w) this._blob(w).catch(() => {});
    VG.api("/ve/api/mic/cancel", {}).catch(() => {});
  },
};

/* ---------- red bar: the VPN of Claude Code on the home PC is down (Claude Code is stopped by the kill switch) ---------- */
VG.ccvpn = {
  el: null, wait: null,
  mount() {
    const d = document.createElement("div");
    d.className = "ccvpn";
    d.innerHTML = `<i></i><span>VPN выключен, Claude Code на компе остановлен</span><button>Переподключить</button><button data-re class="hidden">Перезапустить Claude</button>`;
    d.querySelector("button").onclick = () => this.reconnect();
    d.querySelector("[data-re]").onclick = () => VG.ccre.start();
    document.body.appendChild(d);
    this.el = d;
  },
  update(pc) {
    if (!this.el) this.mount();
    const cc = (pc || {}).cc || {};
    const down = !!(pc && pc.online && cc.installed && !cc.ok);
    this.el.classList.toggle("show", down || !!this.wait);
    const b = this.el.querySelector("button");
    VG.ccre.draw();
    if (this.wait) {
      const rep = cc.reply || {};
      if (rep.id === this.wait.id || Date.now() - this.wait.t > 90000) {
        const ok = /"ok":true/.test(rep.out || "");
        VG.toast(rep.id === this.wait.id ? (ok ? "VPN снова работает" : "VPN не поднялся, попробуй ещё раз") : "Комп не ответил");
        this.wait = null;
      }
    }
    b.disabled = !!this.wait;
    b.textContent = this.wait ? "Переподключаю…" : "Переподключить";
  },
  async reconnect() {
    const r = await VG.api("/api/pc/ccvpn", {}).catch(e => ({ ok: false, error: e.message }));
    if (!r.ok) { VG.toast(r.error || "Не получилось"); return; }
    this.wait = { id: r.id, t: Date.now() };
    this.update(VG.jobs.pc);
  },
};

/* ---------- «Перезапустить Claude» (app/hub.py): only in the owner's VG — in Settings → «Сервер» and in the red bar ---------- */
VG.ccre = {
  s: {}, own: false, _t: 0,
  text() {
    const s = this.s;
    return s.state === "running" ? (s.step || "Перезапускаю") + "…" : s.state === "error" ? s.error : s.state === "done" ? "Перезапущен, отвечает" : "Если Claude на компе завис или не отвечает. Игры и программы там не закроются";
  },
  row() {
    const s = this.s, run = s.state === "running";
    return `<div class="srow" data-ccre><div class="stx"><b>Claude на сервере</b><small class="${s.state === "error" ? "bad" : ""}">${VG.esc(this.text())}</small></div>
      <div class="sbtns"><button class="btn ghost" data-ccre-go${run ? " disabled" : ""}>${run ? "Перезапускаю…" : "Перезапустить"}</button></div></div>`;
  },
  draw() {
    const r = document.querySelector("#set-hub [data-ccre]"), el = VG.ccvpn.el, run = this.s.state === "running";
    if (r) r.outerHTML = this.row();
    if (!el) return;
    const b = el.querySelector("[data-re]");
    b.classList.toggle("hidden", !this.own); b.disabled = run; b.textContent = run ? "Перезапускаю…" : "Перезапустить Claude";
    el.querySelector("span").textContent = this.own && (run || this.s.state === "error") ? this.text() : "VPN выключен, Claude Code на компе остановлен";
  },
  async start(force) {
    if (this.s.state === "running") return;
    if (!force && !confirm("Перезапустить Claude на сервере?\n\nОтветы, которые он сейчас пишет там, оборвутся. Чаты и файлы останутся. Займёт около минуты.")) return;
    const r = await VG.api("/api/hub/restart", { force: !!force }).catch(e => ({ ok: false, error: e.message }));
    if (r.busy) {
      if (confirm(`Сейчас Claude отвечает другим людям: ${r.busy}. Всё равно перезапустить?`)) return this.start(true);
      return;
    }
    if (!r.ok) { this.s = { state: "error", error: r.error || "Не получилось" }; this.draw(); VG.toast(this.s.error); return; }
    this.s = r; this.draw(); this.poll(Date.now());
  },
  poll(t0) {
    clearTimeout(this._t);
    this._t = setTimeout(async () => {
      const r = await VG.api("/api/hub/restart").catch(() => null);
      if (r && r.ok && r.state !== "idle") this.s = r;                 // one missed answer is not the end: the server may be starting
      if (this.s.state === "running" && Date.now() - t0 > 480000) this.s = { state: "error", error: "Комп не ответил" };
      this.draw();
      if (this.s.state === "running") return this.poll(t0);
      VG.toast(this.s.state === "done" ? "Claude на сервере перезапущен" : this.s.error || "Не получилось");
      if (this.s.state === "done") VG.jobs.load();
    }, 1500);
  },
};

/* ---------- jobs queue (button next to the gear): every heavy job, Mac and the home PC ---------- */
VG.jobs = {
  items: [], open: false, _t: null,
  MODE: { img: "ФОТО", vs: "АУДИО", gm: "АУДИО", vc: "АУДИО", vd: "VE", ve: "VE", up: "ФОТО" },
  async load() {
    try { const r = await VG.api("/api/jobs"); this.items = r.items || []; this.pc = r.pc || {}; this.free = r.free || {}; this.badge(r); VG.ccvpn.update(this.pc); if (this.open) this.render(); }
    catch {}
  },
  badge(r) {
    const b = $("jobsBadge");
    b.textContent = r.active || "";
    b.classList.toggle("hidden", !r.active);
    b.classList.toggle("wait", !!r.waiting && r.waiting === r.active);
  },
  show(on) {
    this.open = on;
    $("jobs").classList.toggle("hidden", !on);
    if (on) { this.render(); this.load(); }
    clearInterval(this._t);
    this._t = setInterval(() => this.load(), on ? 1200 : 4000);
  },
  pcLine() {
    const pc = this.pc || {}, el = $("jobs-pc");
    el.className = "jobs-pc" + (!pc.online ? " off" : pc.busy ? " busy" : "");
    const fr = this.free || {};
    el.textContent = fr.text || (!pc.online ? "Комп не в сети" : pc.mode === "human" ? "За компом человек" : "Комп: твой режим · RTX 3070 Ti");
    if (fr.state === "error") el.className = "jobs-pc busy";
    // whose PC it is (Dima, 2026-12-12): «Взять комп» closes everything there, «Отдать комп» stops our jobs
    // pressed again during the countdown (or after «не закрыл: рендер») = the emergency reset, right now
    const b = $("jobs-free"), run = fr.state === "running", now = !!fr.can_now;
    b.classList.toggle("show", run || now || !!pc.online);
    b.classList.toggle("give", !run && !now && pc.mode !== "human");
    b.classList.toggle("run", run && !now);
    b.classList.toggle("now", now);
    b.querySelector("span").textContent = now ? "Сбросить сейчас" : run ? "Забираю…" : pc.mode === "human" ? "Взять комп" : "Отдать комп";
    b.title = now ? "Не ждать отсчёта: закрыть всё на компе сразу"
      : pc.mode === "human" ? "Комп под тебя: окно с отсчётом 2 мин, потом закрою там игры и программы, и твои задачи получат всё железо"
      : "Отдать комп человеку: твои задачи там остановятся и подождут";
  },
  async freePc() {
    const now = !!(this.free || {}).can_now;
    if (now) {
      if (!confirm("Сбросить комп прямо сейчас?\n\nБез отсчёта и без проверок: закрою все игры и программы, даже если там что-то рендерится или качается. Несохранённое пропадёт.")) return;
    } else if (this.pc?.mode !== "human") {
      if (!confirm("Отдать комп?\n\nТвои задачи там сразу остановятся и продолжатся, когда заберёшь комп обратно.")) return;
      const r = await VG.api("/api/jobs/pcmode", { mode: "human" });
      if (!r.ok) { VG.toast(r.error || "Не получилось"); return; }
      this.pc = r.pc || this.pc; this.pcLine(); return;
    } else if (!this.pc.agent) {                       // nobody is logged on: nothing to close
      const r = await VG.api("/api/jobs/pcmode", { mode: "dima" });
      if (!r.ok) { VG.toast(r.error || "Не получилось"); return; }
      this.pc = r.pc || this.pc; this.pcLine(); return;
    } else if (!confirm("Взять комп под себя?\n\nНа компе появится окно с отсчётом 2 минуты (кнопкой или мышкой можно отменить). Потом закроются игры и программы. Если там что-то рендерится или качается — ничего не закрою.")) return;
    const r = await VG.api("/api/jobs/pcfree", { now });
    if (!r.ok) { VG.toast(r.error || "Не получилось"); return; }
    this.free = r.free || {}; this.pcLine();
  },
  render() {
    this.pcLine();
    const list = $("jobs-list"), esc = VG.esc;
    const active = this.items.filter(i => ["running", "waiting", "queued"].includes(i.state));
    const done = this.items.filter(i => !["running", "waiting", "queued"].includes(i.state));
    if (!this.items.length) { list.innerHTML = `<div class="jobs-empty">Сейчас ничего не идёт.<br>Здесь появляются все задачи VG: загрузки и проекты VE, расшифровка, чистка голоса, VoiceSwap, картинки — и на Mac, и на компе.</div>`; return; }
    const row = (i) => {
      const lane = (w) => `<button data-a="where" data-w="${w}" class="${i.where === w ? "on" : ""}"${i.can_where && i.where !== w ? "" : " disabled"}>${w === "mac" ? "Mac" : "Комп"}</button>`;
      const st = i.state === "queued" ? (i.status_text && i.status_text !== "В очереди" ? i.status_text : "В очереди" + (i.pos ? ` · ${i.pos + 1}-я` : ""))
        : i.state === "done" ? "Готово" : i.state === "cancelled" ? "Остановлено" : (i.status_text || "Идёт…");
      const pct = Math.round((i.progress || 0) * 100);
      const live = ["running", "waiting", "queued"].includes(i.state);
      return `<div class="jrow ${i.state}" data-mode="${i.mode}" data-id="${esc(i.id)}">
        <span class="jm">${this.MODE[i.mode] || i.mode.toUpperCase()}</span>
        <div class="jt"><b title="${esc(i.title)}">${esc(i.title)}</b><small>${esc(i.kind)} · ${esc(st)}</small>
          ${live ? `<div class="jbar"><i style="width:${i.state === "waiting" ? 100 : pct}%"></i></div>` : ""}</div>
        <div class="jw${i.can_where ? "" : " locked"}">${lane("mac")}${lane("pc")}</div>
        <div class="ja">${live ? `<button data-a="up" title="Выше"${i.can_move ? "" : " disabled"}>↑</button><button data-a="down" title="Ниже"${i.can_move ? "" : " disabled"}>↓</button><button data-a="cancel" title="Остановить"${i.can_cancel ? "" : " disabled"}>✕</button>` : ""}</div>
      </div>`;
    };
    list.innerHTML = (active.length ? `<div class="jobs-h">Сейчас и в очереди</div>` + active.map(row).join("") : "")
      + (done.length ? `<div class="jobs-h">Готово</div>` + done.map(row).join("") : "");
  },
  async act(el) {
    const r = el.closest(".jrow"); if (!r || el.disabled) return;
    const body = { mode: r.dataset.mode, id: r.dataset.id, action: el.dataset.a, where: el.dataset.w };
    try {
      const res = await VG.api("/api/jobs/action", body);
      if (res.items) { this.items = res.items; this.render(); }
      if (!res.ok) { VG.toast(res.error || "Не получилось"); return; }
      if (body.action === "where") VG.toast(body.where === "mac" ? "Перенёс на Mac — начнёт, как только Mac освободится" : "Перенёс на комп");
    } catch (e) { VG.toast(e.message || "Не получилось"); this.load(); }
  },
};
$("jobsBtn").onclick = () => VG.jobs.show(true);
$("jobs-close").onclick = () => VG.jobs.show(false);
$("jobs-free").onclick = () => VG.jobs.freePc();
$("jobs").addEventListener("click", e => { if (e.target === $("jobs")) VG.jobs.show(false); });
$("jobs-list").addEventListener("click", e => { const b = e.target.closest("button[data-a]"); if (b) VG.jobs.act(b); });
VG.jobs.show(false);
VG.jobs.load();

/* ---------- updates: «Основное → Обновления» (app/update.py) ---------- */
VG.update = {
  s: {}, _t: 0,
  async load() { try { this.show(await VG.api("/api/update")); } catch {} },
  ago(t) {
    if (!t) return "";
    const m = Math.round((Date.now() / 1000 - t) / 60);
    return m < 1 ? "только что" : m < 60 ? m + " мин назад" : m < 1440 ? Math.round(m / 60) + " ч назад" : Math.round(m / 1440) + " дн назад";
  },
  show(s) {
    this.s = s || {};
    const st = $("set-updState"), go = $("set-updGo"), chk = $("set-updCheck");
    if (!st) return;
    $("set-updAuto").checked = s.auto !== false;
    this.soon(s.soon);
    $("set-updVer").textContent = "VG " + (s.version || "—") + (s.checked ? " · проверено " + this.ago(s.checked) : "");
    const work = ["checking", "downloading", "installing", "restarting"].includes(s.state);
    let text = "", cls = "sstate";
    if (work) text = (s.msg || "Проверяю…") + (s.pct && s.state !== "checking" ? " " + s.pct + "%" : "");
    else if (s.state === "error") { text = s.msg; cls += " bad"; }
    else if (s.available) { text = "Есть новая версия " + s.latest + (s.notes ? " — " + s.notes : ""); cls += " ok"; }
    else if (s.error) { text = s.error; cls += " bad"; }
    else if (s.checked) text = "Установлена последняя версия";
    else if (!s.feed) text = "Можно обновить из файла — перетащи .vgupdate в окно VG";
    st.textContent = text; st.className = cls; st.title = text;
    go.classList.toggle("hidden", !(s.available && !s.dev) || work);
    chk.disabled = work; $("set-updFile").disabled = work;
    chk.classList.toggle("dim", !s.feed);
    chk.title = s.feed ? "Проверить обновления по сети" : "Обновление по сети ещё не настроено";
    clearTimeout(this._t);
    if (work) this._t = setTimeout(() => this.load(), 700);
  },
  async check() {
    if (!this.s.feed) { VG.toast("Обновление по сети ещё не настроено — пока из файла"); return; }
    this.show({ ...this.s, state: "checking", msg: "Проверяю…" });
    const r = await VG.api("/api/update/check", {}).catch(e => ({ ok: false, error: e.message }));
    this.show(r.ok ? r : { ...r, state: "error", msg: r.error });
  },
  async install(body) {
    if (this.s.busy) { VG.toast(this.s.busy); return; }
    const r = await VG.api("/api/update/install", body || {}).catch(e => ({ ok: false, error: e.message }));
    if (!r.ok) { VG.toast(r.error || "Не получилось"); }
    this.show(r);
  },
  async pick() {
    const p = await window.pywebview?.api?.pick_update_file?.();
    if (p) this.fromFile(p);
  },
  fromFile(path) {
    const name = path.split(/[\\/]/).pop();
    const exe = /\.exe$/i.test(name);
    if (!confirm("Установить обновление VG из файла?\n\n" + name + "\n\n" + (exe
      ? "VG закроется и запустит эту версию. Твои данные, модели и настройки останутся."
      : "VG проверит подпись разработчика, обновится и перезапустится. Твои данные и настройки останутся."))) return;
    VG.openSettings();
    this.install({ path });
  },
};
/* the coming restart (Dima, 2026-12-25): whoever works in VG sees it five minutes before; the server learns from the page
   whether anybody is here */
{
  let card = null, at = 0, tick = 0, touched = 0, typed = 0;
  const left = () => { const s = Math.max(0, Math.round((at - Date.now()) / 1000)); return s > 0 ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : ""; };
  const draw = () => { if (card) card.querySelector("b").textContent = left() ? "VG обновится через " + left() : "VG сейчас обновится"; };
  VG.update.soon = (p) => {
    if (!p) { if (card) { card.remove(); card = null; clearInterval(tick); } return; }
    if (!at || !card || Math.abs(at - Date.now() - p.in * 1000) > 2500) at = Date.now() + p.in * 1000;
    if (!card) {
      card = document.createElement("div");
      card.className = "updsoon"; card.setAttribute("role", "status");
      card.innerHTML = `<b></b><small>Версия ${VG.esc(p.version || "")}. Он перезапустится сам, чаты и файлы останутся на месте</small>
        <div><button data-a="later">Позже</button><button class="go" data-a="now">Обновить сейчас</button></div>`;
      card.querySelector('[data-a="later"]').onclick = async () => { VG.update.soon(null); await VG.api("/api/update/later", {}).catch(() => {}); VG.toast("Хорошо, вернусь к этому через 3 часа"); };
      card.querySelector('[data-a="now"]').onclick = () => { VG.update.soon(null); VG.toast("Обновляюсь…"); VG.update.install(); };
      document.body.appendChild(card);
      clearInterval(tick); tick = setInterval(draw, 1000);
    }
    draw();
  };
  const alive = async () => {
    const now = Date.now(), body = { active: now - touched < 25000, typing: now - typed < 12000 };
    try { const r = await VG.api("/api/update/alive", body); if (r?.ok) VG.update.soon(r.soon); } catch {}
  };
  for (const e of ["pointerdown", "pointermove", "wheel", "keydown"]) addEventListener(e, () => { touched = Date.now(); }, { passive: true, capture: true });
  addEventListener("input", () => { typed = Date.now(); }, true);
  const loop = () => setTimeout(() => alive().finally(loop), card ? 5000 : 20000);
  loop();
}
$("set-updAuto").onchange = async (e) => {
  const r = await VG.api("/api/update/auto", { on: e.target.checked }).catch(() => ({ ok: false }));
  if (!r.ok) { e.target.checked = !e.target.checked; VG.toast("Не получилось сохранить"); return; }
  VG.update.show(r);
  VG.toast(e.target.checked ? "VG будет обновляться сам" : "Обновляться будет только по кнопке");
};
$("set-updCheck").onclick = () => VG.update.check();
$("set-updFile").onclick = () => VG.update.pick();
$("set-updGo").onclick = () => VG.update.install();

/* ---------- Settings → «Устройства · приоритет» (app/devices.py) ---------- */
VG.devs = {
  d: {},
  async load() { try { this.show(await VG.api("/api/devices")); } catch {} },
  show(d) {
    this.d = d || {};
    const list = this.d.devices || [];
    $("set-dev").classList.toggle("hidden", list.length < 2);
    const st = (s) => !s ? "" : s.ok ? (s.free ? "свободен" : "занят") : s.note;
    $("set-devList").innerHTML = list.map((x, i) => {
      const m = x.modes || {};
      const pw = x.wol && !x.online ? `<button class="wake" data-wake${x.waking ? " disabled" : ""}>${x.waking ? "Включается…" : "Включить"}</button>` : "";
      return `<div class="sdi" data-id="${x.id}"><span class="n">${i + 1}</span><b>${VG.esc(x.name)}</b>
        <small>CC: ${VG.esc(st(m.cc))} · IMG: ${VG.esc(st(m.img))}</small>${pw}
        <button data-mv="-1" title="Выше"${i ? "" : " disabled"}>↑</button><button data-mv="1" title="Ниже"${i < list.length - 1 ? "" : " disabled"}>↓</button></div>`;
    }).join("");
  },
  async move(id, dir) {
    const o = (this.d.order || []).slice(), i = o.indexOf(id), j = i + dir;
    if (i < 0 || j < 0 || j >= o.length) return;
    [o[i], o[j]] = [o[j], o[i]];
    this.show(await VG.api("/api/devices", { order: o }));
  },
};
$("set-devList").addEventListener("click", async e => {
  const b = e.target.closest("button[data-mv]"); if (b) return VG.devs.move(b.closest(".sdi").dataset.id, +b.dataset.mv);
  if (e.target.closest("button[data-wake]")) {
    const r = await VG.api("/api/devices/wake", {}).catch(err => ({ ok: false, error: err.message }));
    if (!r.ok) VG.toast(r.error || "Не получилось"); else VG.toast("Отправил сигнал. Комп включится примерно за минуту");
    if (r.devices) VG.devs.show(r);
    clearInterval(VG.devs.tm);
    let n = 0; VG.devs.tm = setInterval(() => { if (++n > 30 || $("settings").classList.contains("hidden")) clearInterval(VG.devs.tm); VG.devs.load(); }, 5000);
  }
});

/* ---------- Settings → «Сервер» (app/hub.py): the owner gives codes and sees devices; another device connects by code */
VG.hub = {
  d: {}, devs: null, code: null,
  async load() {
    this.d = await VG.api("/api/hub").catch(() => ({})) || {}; VG.ccre.own = !!this.d.owner;
    if (this.d.owner) this.render();       // the restart button must be there also when the server itself is stuck
    const [o, br, sy] = await Promise.all([VG.api("/api/hub/devices").catch(() => null),
      VG.api("/api/bridge").catch(() => null), VG.api("/api/sync").catch(() => null)]);
    VG.fb?.check();
    this.asked = true; this.devs = o && o.ok ? o : null; this.br = br && br.ok ? br : null; this.sy = sy && sy.ok ? sy : null;
    this.render();
  },
  /* the working folder (app/sync.py): a folder here mirrors ~/sync on the server, both ways */
  syncRow() {
    const s = this.sy;
    if (!s || !s.available) return "";
    const ago = s.last ? Math.max(0, Math.round((Date.now() / 1000 - s.last) / 60)) : null;
    const st = !s.on ? "Выключено. Включи — и эта папка будет одной и той же здесь и на сервере (там ~/sync)"
      : s.busy ? "Синхронизирую…"
      : s.error ? "Ошибка: " + VG.esc(s.error)
      : ago === null ? "Сейчас синхронизирую" : `Синхронизировано ${ago ? ago + " мин назад" : "только что"} · файлов ${s.files}`;
    return `<div class="srow" data-sync><div class="stx"><b>Рабочая папка</b>
      <small>${VG.esc(s.dir)} ↔ сервер ~/sync</small><small>${st}</small></div>
      <div class="sbtns"><button class="btn ghost" data-sync-pick>Папка…</button>${s.on ? `<button class="btn ghost" data-sync-open>Открыть</button><button class="btn ghost" data-sync-now>Сейчас</button>` : ""}
      <label class="tg"><input type="checkbox" data-sync-sw${s.on ? " checked" : ""}><i></i></label></div></div>`;
  },
  async setSync(b) {
    const r = await VG.api("/api/sync", b).catch(() => null);
    if (r && r.ok) this.sy = r;
    this.render();
    if (b.on) { VG.toast("Рабочая папка включена: синхронизирую"); setTimeout(() => this.refreshSync(), 3000); }
  },
  async refreshSync() {
    const r = await VG.api("/api/sync").catch(() => null);
    if (r && r.ok) { this.sy = r; if (!$("settings").classList.contains("hidden")) this.render(); if (r.busy) setTimeout(() => this.refreshSync(), 2000); }
  },
  /* the bridge (app/bridge.py): Claude thinks on the server, works with files and programs of THIS computer */
  bridgeRow() {
    if (!this.br || !(this.devs || (this.d.connected && this.d.claude !== false))) return "";
    const on = !!this.br.on;
    return `<div class="srow" data-bridge><div class="stx"><b>Claude работает на этом компьютере</b>
      <small>${on ? `Claude на сервере видит файлы и запускает команды здесь (${VG.esc(this.br.name || "")}). Каждое действие видно в чате` : "Выключено: Claude видит только сервер. Включи, чтобы он работал с твоими файлами и программами"}</small></div>
      <div class="sbtns"><label class="tg"><input type="checkbox" data-bridge-sw${on ? " checked" : ""}><i></i></label></div></div>`;
  },
  async setBridge(on) {
    if (on && !confirm("Разрешить Claude на сервере работать на этом компьютере?\n\nОн сможет читать и менять файлы и запускать команды здесь — как ты сам. Все его действия будут видны в чате. Выключить можно в любой момент.")) { this.render(); return; }
    const r = await VG.api("/api/bridge", { on }).catch(() => null);
    if (r && r.ok) this.br = r;
    this.render();
    VG.toast(on ? "Готово: со следующего сообщения Claude работает на этом компьютере" : "Мост выключен");
  },
  render() {
    const box = $("set-hub"), gb = (b) => (b / 2 ** 30).toFixed(1).replace(".", ",") + " ГБ";
    let h = this.d.owner ? VG.ccre.row() : "";
    if (this.devs) {                       // the owner: this Mac reaches the server
      h += `<div class="srow"><div class="stx"><b>Подключить человека</b><small>Выбери, что ему можно, и отправь код</small></div>
        <div class="sbtns"><button class="btn primary" data-give>Новый код</button></div></div>`;
      for (const x of this.devs.devices || []) {
        const st = x.storage || {}, b = x.budget || {}, f = x.five || {};
        const dv = x.drive || {}, pc = (v) => String(v ?? 0).replace(".", ",");
        h += `<div class="srow" data-id="${x.id}"><div class="stx"><b>${VG.esc(x.name)}</b>
          <small>${dv.quota ? `диск ${gb(dv.used || 0)} из ${gb(dv.quota)}` : "без диска"}${x.claude === false ? " · без Claude Code" : `${f.limit ? ` · 5 ч ${pc(f.spent)}% из ${f.limit}%` : ""} · неделя ${pc(b.spent)}% из ${b.limit}%`}</small></div>
          <div class="sbtns"><button class="btn ghost" data-tune>Настроить</button><button class="btn ghost" data-revoke>Отключить</button></div></div>`;
      }
    } else if (this.d.owner) {
      h += `<div class="srow"><div class="stx"><b>Подключить человека</b><small>${this.asked ? "Сервер сейчас не отвечает" : "Связываюсь с сервером…"}</small></div></div>`;
    } else if (this.d.connected) {          // a paired device
      const st = this.d.storage || {};
      h += `<div class="srow"><div class="stx"><b>${VG.esc(this.d.name)} · подключено</b>
        <small>${this.d.claude === false ? "Сервер" : "Claude Code работает на сервере"} ${VG.esc(this.d.host || "")}${st.quota ? ` · место ${gb(st.used)} из ${gb(st.quota)}` : ""}${this.d.online === false ? " · сервер сейчас не отвечает" : ""}</small></div>
        <div class="sbtns">${this.d.claude === false ? `<button class="btn ghost" data-pair title="Нужен отдельный код от владельца сервера">Код для Claude</button>` : ""}<button class="btn ghost" data-leave>Отключиться</button></div></div>`;
    } else {
      h += `<div class="srow"><div class="stx"><b>Сервер</b><small>Есть код от владельца сервера? Введи его здесь</small></div>
        <div class="sbtns"><button class="btn primary" data-pair>Подключиться по коду</button></div></div>`;
    }
    box.innerHTML = h + this.bridgeRow() + this.syncRow();
  },
  openPair() {
    $("pair-code").value = ""; $("pair-name").value = ""; $("pair-err").textContent = "";
    $("pair-steps").classList.remove("two");
    $("pairm").classList.remove("hidden");
    setTimeout(() => $("pair-code").focus(), 80);
  },
  async next() {
    $("pair-err").textContent = "";
    const b = $("pair-next");
    if (b.disabled) return;
    b.disabled = true; b.textContent = "Проверяю…";            // the check can take a few seconds: show it was pressed
    const r = await VG.api("/api/hub/check", { code: $("pair-code").value }).catch(e => ({ ok: false, error: e.message }));
    b.disabled = false; b.textContent = "Дальше";
    if (!r.ok) { $("pair-err").textContent = r.error || "Не получилось"; return; }
    if (this.d.connected && $("pair-code").value.includes(this.d.host)) return this.go();      // this device already has a name there
    $("pair-steps").classList.add("two");
    setTimeout(() => $("pair-name").focus(), 380);
  },
  async go() {
    $("pair-err").textContent = "";
    const r = await VG.api("/api/hub/pair", { code: $("pair-code").value, name: $("pair-name").value }).catch(e => ({ ok: false, error: e.message }));
    if (!r.ok) { $("pair-err").textContent = r.error || "Не получилось"; return; }
    $("pairm").classList.add("hidden");
    VG.toast(`Готово: «${r.name}» подключено.` + (r.claude ? " Claude Code — во вкладке CC" : ""));
    this.load();
    VG.modes.cc?.reload?.(); VG.modes.dk?.reload?.();
    VG.setup?.refresh?.();
  },
};
$("set-hub").addEventListener("change", e => {
  if (e.target.matches("[data-bridge-sw]")) VG.hub.setBridge(e.target.checked);
  if (e.target.matches("[data-sync-sw]")) VG.hub.setSync({ on: e.target.checked });
});
$("set-hub").addEventListener("click", async e => {
  const t = e.target;
  if (t.closest("[data-sync-pick]")) {
    let d = null;
    try { d = await window.pywebview.api.pick_folder(VG.hub.sy?.dir || null); } catch { d = null; }
    if (d) VG.hub.setSync({ dir: d, on: true });
    return;
  }
  if (t.closest("[data-sync-open]")) return VG.api("/api/sync/open", {});
  if (t.closest("[data-sync-now]")) { VG.hub.sy.busy = true; VG.hub.render(); const r = await VG.api("/api/sync/now", {}).catch(() => null); if (r) VG.hub.sy = r; return VG.hub.render(); }
  if (t.closest("[data-pair]")) return VG.hub.openPair();
  if (t.closest("[data-ccre-go]")) return VG.ccre.start();
  if (t.closest("[data-give]")) return VG.give.open(null);
  if (t.closest("[data-tune]")) return VG.give.open((VG.hub.devs?.devices || []).find(x => x.id === t.closest(".srow").dataset.id));
  if (t.closest("[data-revoke]")) {
    const row = t.closest(".srow"), name = row.querySelector("b").textContent;
    if (!confirm(`Отключить «${name}»? Устройство больше не сможет работать на сервере. Его файлы на сервере останутся.`)) return;
    await VG.api("/api/hub/device/" + row.dataset.id, { revoke: true });
    return VG.hub.load();
  }
  if (t.closest("[data-leave]")) {
    if (!confirm("Отключить это устройство от сервера? Чаты здесь останутся, но продолжить их можно будет только после нового кода.")) return;
    await VG.api("/api/hub/leave", {}); VG.hub.load(); VG.modes.cc?.reload?.(); VG.modes.dk?.reload?.();
  }
});
/* what a person may use: chosen before the code is made, changed later in the same sheet */
VG.give = {
  x: null,
  open(x) {
    this.x = x || null;
    const free = VG.hub.devs?.drive_free, d = x || { claude: false, budget: { limit: 10 }, drive: { quota: 50 * 2 ** 30 } };
    $("give-title").textContent = x ? x.name : "Новый код";
    $("give-claude").checked = d.claude !== false && !!x;
    $("give-pct").value = String(d.budget?.limit ?? 10).replace(".", ",");
    $("give-gb").value = String(Math.round((d.drive?.quota || 0) / 2 ** 30 * 10) / 10).replace(".", ",");
    $("give-free").textContent = (free != null ? `Свободно ${Math.floor(free / 2 ** 30)} ГБ. ` : "") + "0 — без диска";
    $("give-go").textContent = x ? "Сохранить" : "Создать код";
    $("give-out").classList.add("hidden"); $("give-note").textContent = "";
    this.sync(); $("givem").classList.remove("hidden");
  },
  sync() { $("give-pctRow").classList.toggle("hidden", !$("give-claude").checked); },
  num(id) { const v = parseFloat($(id).value.replace(",", ".")); return isFinite(v) && v >= 0 ? v : null; },
  async go() {
    const gb = this.num("give-gb"), pct = this.num("give-pct"), claude = $("give-claude").checked;
    if (gb === null || (claude && (pct === null || pct > 100))) { $("give-note").textContent = "Проверь числа"; return; }
    const b = { claude, drive_gb: gb, ...(claude ? { budget_pct: pct } : {}) }, btn = $("give-go");
    btn.disabled = true;
    const r = await VG.api(this.x ? "/api/hub/device/" + this.x.id : "/api/hub/code", b).catch(e => ({ ok: false, error: e.message }));
    btn.disabled = false;
    if (!r.ok) { $("give-note").textContent = r.error || "Сервер не отвечает"; return; }
    if (this.x) { $("givem").classList.add("hidden"); VG.toast("Сохранено"); return VG.hub.load(); }
    $("give-code").textContent = r.pair; $("give-out").classList.remove("hidden");
    $("give-note").textContent = "Одноразовый, живёт 15 минут. Вводить в VG: Настройки → Сервер"; btn.textContent = "Ещё один код";
  },
};
$("give-close").onclick = () => { $("givem").classList.add("hidden"); VG.hub.load(); };
$("give-claude").onchange = () => VG.give.sync();
$("give-go").onclick = () => VG.give.go();
$("give-copy").onclick = async () => { const c = $("give-code").textContent; if (window.pywebview?.api?.copy) await window.pywebview.api.copy(c); else navigator.clipboard?.writeText(c); VG.toast("Код скопирован"); };
$("pair-close").onclick = () => $("pairm").classList.add("hidden");
$("pair-next").onclick = () => VG.hub.next();
$("pair-back").onclick = () => $("pair-steps").classList.remove("two");
$("pair-go").onclick = () => VG.hub.go();
$("pair-code").addEventListener("keydown", e => { if (e.key === "Enter") VG.hub.next(); });
$("pair-name").addEventListener("keydown", e => { if (e.key === "Enter") VG.hub.go(); });

/* ---------- Settings → Figma (app/figma.py): the bar inside the Figma app ---------- */
VG.figma = {
  d: {}, tm: null,
  async load() {
    const r = await VG.api("/api/figma").catch(() => null);
    if (r && r.ok) { this.d = r; this.render(); }
    clearTimeout(this.tm);                                  // while Settings are open: see the plugin come online
    if (this.d.on && !$("settings").classList.contains("hidden")) this.tm = setTimeout(() => this.load(), 3000);
  },
  render() {
    const d = this.d, live = d.on && d.seen !== null && d.seen < 90;
    const st = !d.on ? "Плашка с ИИ прямо в Figma: видит выделенное и рисует в файле"
      : d.error ? VG.esc(d.error) : live ? "Figma подключена"
      : d.linked ? "Включено. Открой плашку в Figma: Plugins → Development → VG или ⌥⌘P" : "Осталось один раз добавить плагин в приложении Figma:";
    const steps = d.on && !d.error && !live && !d.linked ? ["1. Открой любой файл в приложении Figma (не в браузере)",
      "2. Меню Plugins → Development → Import plugin from manifest…", "3. Выбери файл manifest.json в папке «VG Figma»",
      "4. Запуск: Plugins → Development → VG. Ещё раз — ⌥⌘P"].map(x => `<div class="ms">${x}</div>`).join("") : "";
    const h = `<div class="mrow"><label class="tg" title="ИИ в Figma"><input type="checkbox" data-fg-sw${d.on ? " checked" : ""}><i></i></label>
      <div class="mx"><div class="mn">Figma</div><div class="ms${d.error && d.on ? " err" : live ? " ok" : ""}">${st}</div>${steps}
      <div class="mb">${d.on ? `<button class="btn ghost" data-fg-dir>Показать файл плагина</button>` : ""}</div></div></div>`;
    if (h !== this.h) { this.h = h; $("set-figma").innerHTML = h; }
  },
};
$("set-figma").addEventListener("click", e => {
  if (e.target.closest("[data-fg-dir]")) VG.api("/api/figma/reveal", {}).catch(err => VG.toast(err.message));
});
$("set-figma").addEventListener("change", async e => {
  if (!e.target.matches("[data-fg-sw]")) return;
  const r = await VG.api("/api/figma", { on: e.target.checked }).catch(err => ({ ok: false, error: err.message }));
  if (!r.ok) VG.toast(r.error || "Не получилось");
  VG.figma.h = null; VG.figma.load();
});

/* ---------- Settings → «Доступы» (app/perms.py): a switch per macOS permission ---------- */
VG.perms = {
  d: {}, hint: {},
  ROWS: [
    { k: "disk", t: "Полный доступ к диску", s: "Видео из закрытых аккаунтов в VD (cookies Safari)",
      on: "Открыл Настройки. Включи VG в списке. Нет в списке — нажми «+» и выбери VG в Программах. Потом перезапусти VG.",
      off: "Открыл Настройки. Выключи VG в списке и перезапусти VG." },
    { k: "mic", t: "Микрофон", s: "Голосовые команды в монтаже",
      on: "Mac спросил разрешение — нажми «Разрешить».",
      denied: "Открыл Настройки. Включи «VG Mic» в списке.", off: "Доступ снят. В следующий раз Mac спросит снова." },
    { k: "notify", t: "Уведомления", s: "Сообщить, когда всё готово или что-то сломалось",
      on: "Пришло тестовое уведомление? Если нет — нажми «Настройки» и включи «Редактор скриптов».", off: "" },
  ],
  WIN: {      // Windows (2026-12-07): no Full Disk Access; mic and notifications live in Windows Settings
    mic: { t: "Микрофон", s: "Голосовые команды и диктовка", on: "Открыл параметры Windows: включи доступ к микрофону для приложений.", off: "Открыл параметры Windows." },
    notify: { t: "Уведомления", s: "Сообщить, когда всё готово или что-то сломалось", on: "", off: "" },
  },
  rows() { return this.d.win ? ["mic", "notify"].map(k => ({ k, ...this.WIN[k] })) : this.ROWS; },
  isOn(k) { const v = this.d[k]; return k === "notify" ? !!v : v === "ok" || v === "probing" || v === "restart"; },
  status(k) {
    const v = this.d[k];
    if (k === "notify") return v ? "включены" : "выключены";
    if (k === "mic" && this.d.mic_app === false && !this.d.win) return "помощник не установлен";
    return { ok: "разрешено", denied: "запрещено", probing: "ждёт ответа…", restart: "включится после перезапуска VG" }[v] || "не проверено";
  },
  async load() { try { this.show(await VG.api("/api/perms")); } catch {} },
  show(d) {
    const was = this.d.mic;
    this.d = d || {};
    if (was === "probing" && this.d.mic === "denied") { this.hint.mic = "denied"; VG.api("/api/perms/mic", { action: "open" }); }
    if (was === "probing" && this.d.mic === "ok") this.hint.mic = "";
    $("set-perms").innerHTML = this.rows().map(r => {
      const h = this.hint[r.k] ? r[this.hint[r.k]] || "" : "";
      return `<div class="srow sperm" data-k="${r.k}"><div class="stx"><b>${r.t}</b><small>${r.s} · <span class="sstate${this.isOn(r.k) ? " ok" : ""}">${this.status(r.k)}</span></small>
        ${h ? `<small class="phint">${VG.esc(h)}</small>` : ""}</div>
        <div class="sbtns">${r.k !== "disk" ? `<button class="btn ghost" data-open>Настройки</button>` : ""}<label class="tg"><input type="checkbox" data-sw${this.isOn(r.k) ? " checked" : ""}><i></i></label></div></div>`;
    }).join("");
    clearTimeout(this.tm);
    if (this.d.mic === "probing") this.tm = setTimeout(() => this.load(), 800);
  },
  async toggle(k) {
    const on = !this.isOn(k);
    this.hint[k] = on ? "on" : "off";
    try { this.show(await VG.api("/api/perms/" + k, { on })); } catch (e) { VG.toast?.(e.message || String(e)); }
  },
};
$("set-perms").addEventListener("change", e => { const row = e.target.closest(".sperm"); if (row && e.target.matches("[data-sw]")) VG.perms.toggle(row.dataset.k); });
$("set-perms").addEventListener("click", e => {
  const row = e.target.closest(".sperm");
  if (row && e.target.closest("[data-open]")) VG.api("/api/perms/" + row.dataset.k, { action: "open" });
});
window.addEventListener("focus", () => { if (!$("settings").classList.contains("hidden")) VG.perms.load(); });

/* ---------- Settings → «Чаты» (app/chats_io.py, Dima 2026-12-06): per AI — import a file, export a zip; Grok and
   ChatGPT also read the site (sign in yourself in the site's window, then every 30 min) ---------- */
VG.chats = {
  ROWS: [
    { e: "claude", t: "Claude Code", s: "Импорт выгрузки claude.ai, ChatGPT, Grok или VG — чаты появятся во вкладке CC" },
    { e: "grok", site: "grok", t: "Grok", s: "Чаты и проекты grok.com — во вкладке GROK" },
    { e: "codex", site: "chatgpt", t: "ChatGPT", s: "Чаты и проекты chatgpt.com — во вкладке Codex" },
  ],
  sites: {},
  async load() { try { this.sites = (await VG.api("/api/chats/sync")).sites || {}; } catch {} this.render(); },
  when(t) { if (!t) return ""; const d = new Date(t * 1000); return d.toLocaleString("ru", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }); },
  render() {
    $("set-chats").innerHTML = this.ROWS.map(r => {
      const x = (r.site && this.sites[r.site]) || {};
      let st = "";
      if (r.site) {
        if (x.busy) st = `<small class="sstate">${VG.esc(x.note || "Читаю…")}</small>`;
        else if (x.error) st = `<small class="sstate bad">${VG.esc(x.error)}</small>`;
        else if (x.on && x.last) st = `<small class="sstate ok">С сайта: ${this.when(x.last)} · ${VG.esc(x.note || "")}</small>`;
        else if (x.on) st = `<small class="sstate">${VG.esc(x.note || "Подключено")}</small>`;
      }
      const site = !r.site ? "" : x.on
        ? `<button class="btn" data-pull${x.busy ? " disabled" : ""}>Обновить</button><button class="btn ghost" data-login title="Окно сайта: войти заново">Войти</button><button class="btn ghost" data-off>Выкл.</button>`
        : `<button class="btn primary" data-login${x.busy ? " disabled" : ""} title="Окно сайта: войди сам, VG будет читать чаты">С сайта</button>`;
      return `<div class="srow" data-e="${r.e}"${r.site ? ` data-site="${r.site}"` : ""}><div class="stx"><b>${r.t}</b><small>${r.s}</small>${st}</div>
        <div class="sbtns">${site}<button class="btn" data-imp>Импорт</button><button class="btn" data-exp>Экспорт</button></div></div>`;
    }).join("");
    clearTimeout(this.tm);
    if (Object.values(this.sites).some(x => x.busy) && !$("settings").classList.contains("hidden")) this.tm = setTimeout(() => this.load(), 2000);
  },
  async imp(e) {
    const p = await window.pywebview?.api?.pick_chats_file?.();
    if (!p) return;
    VG.toast("Импортирую…");
    const r = await VG.api("/api/chats/import", { path: p, engine: e }).catch(err => ({ ok: false, error: err.message }));
    if (!r.ok) return VG.toast(r.error || "Не получилось");
    VG.toast(`${r.source}: новых ${r.added}, обновлено ${r.updated}` + (r.kept ? `, не тронуты (продолжены в VG) ${r.kept}` : ""));
    VG.modes.cc?.reload?.();
  },
  async exp(e) {
    const r = await window.pywebview?.api?.export_chats?.(e);
    if (!r || r.cancelled) return;
    VG.toast(r.ok ? `Сохранено чатов: ${r.chats}` : (r.error || "Не получилось"));
  },
  async site(s, a) {
    const r = await VG.api(`/api/chats/site/${s}/${a}`, {}).catch(() => null);
    if (r && r.sites) this.sites = r.sites;
    if (a === "login") VG.toast("Открыл окно сайта. Войди — окно спрячется само, и VG прочитает чаты");
    this.render();
    clearTimeout(this.tm); this.tm = setTimeout(() => this.load(), 2000);
  },
};
$("set-chats").addEventListener("click", e => {
  const row = e.target.closest(".srow"); if (!row) return;
  const b = e.target.closest("button"); if (!b || b.disabled) return;
  if (b.hasAttribute("data-imp")) return VG.chats.imp(row.dataset.e);
  if (b.hasAttribute("data-exp")) return VG.chats.exp(row.dataset.e);
  if (b.hasAttribute("data-login")) return VG.chats.site(row.dataset.site, "login");
  if (b.hasAttribute("data-pull")) return VG.chats.site(row.dataset.site, "pull");
  if (b.hasAttribute("data-off")) return VG.chats.site(row.dataset.site, "off");
});

/* ---------- Settings sections as tabs (Dima, 2026-12-06): Основное · Персонализация · Доступы · Режимы · Монтаж (only
   while VE is on). A spring-ish pill slides under the chosen tab; the page swaps with a short blur-fade. ---------- */
VG.stab = {
  cur: "main",
  set(t, instant) {
    if (t === "ve" && !VG.prefs.on("ve")) t = "main";
    const changed = t !== this.cur; this.cur = t;
    document.querySelectorAll("#set-tabs button").forEach(b => b.classList.toggle("on", b.dataset.t === t));
    document.querySelectorAll("#settings .sblock[data-tab]").forEach(s => {
      const show = s.dataset.tab === t;
      s.classList.toggle("tabon", show);
      if (show && changed && !instant) s.animate([{ opacity: 0, transform: "translateY(6px)", filter: "blur(6px)" },
        { opacity: 1, transform: "none", filter: "blur(0)" }], { duration: 320, easing: "cubic-bezier(.16,1,.3,1)" });
    });
    this.pill(instant);
    const box = document.querySelector("#settings .srows"); if (box && changed) box.scrollTop = 0;
  },
  pill(instant) {
    const b = document.querySelector(`#set-tabs button[data-t="${this.cur}"]`), p = $("set-tabPill");
    if (!b || !p || !b.offsetWidth) return;
    p.style.transition = instant ? "none" : "";
    p.style.width = b.offsetWidth + "px"; p.style.transform = `translateX(${b.offsetLeft}px)`;
  },
};
$("set-tabs").addEventListener("click", e => { const b = e.target.closest("button[data-t]"); if (b) VG.stab.set(b.dataset.t); });

/* ---------- Персонализация: the two top groups drawn like the top bar; drag a pill to change the priority ---------- */
VG.order = {
  NAME: { claude: "CC", lai: "LAI", grok: "GROK", codex: "Codex", ...FULL },
  TIP: { claude: "Claude Code", lai: "локальный ИИ", grok: "Grok", codex: "Codex (GPT)", ...TIPS },
  on(g, k) {
    const P = VG.prefs, E = P.engines || {};
    if (g !== "ai") return ORDER.includes(k) && P.on(k);
    return P.on("cc") && E[k] !== false;
  },
  render() {
    for (const [g, id] of [["ai", "set-orderAi"], ["ad", "set-orderAd"], ["ph", "set-orderPh"]]) {
      const box = $(id); if (!box) continue;
      const list = (VG.prefs.order[g] || []).filter(k => this.on(g, k));
      box.innerHTML = list.map((k, i) => `<button class="sop${i === 0 ? " first" : ""}" data-k="${k}" title="${VG.esc(this.TIP[k] || k)}">
        <b>${this.NAME[k] || k}</b>${i === 0 && g === "ai" ? "<small>по умолчанию</small>" : `<small>${i + 1}</small>`}</button>`).join("")
        || `<span class="sonone">все выключены в «Режимах»</span>`;
      this.bind(box, g);
    }
  },
  bind(box, g) {
    box.querySelectorAll(".sop").forEach(el => el.addEventListener("pointerdown", (ev) => {
      if (ev.button !== 0) return;
      ev.preventDefault();
      const items = () => [...box.querySelectorAll(".sop")];
      const x0 = ev.clientX, grab = x0 - (box.getBoundingClientRect().left + el.offsetLeft);
      let moved = false, tx = 0;
      el.setPointerCapture(ev.pointerId);
      const flip = (fn) => {                          // smooth reflow of the others
        const before = new Map(items().filter(x => x !== el).map(x => [x, x.getBoundingClientRect().left]));
        fn();
        before.forEach((l, x) => {
          const d = l - x.getBoundingClientRect().left;
          if (d) x.animate([{ transform: `translateX(${d}px)` }, { transform: "none" }], { duration: 260, easing: "cubic-bezier(.2,.9,.25,1.15)" });
        });
      };
      const move = (e) => {
        const dx = e.clientX - x0;
        if (!moved && Math.abs(dx) < 4) return;
        moved = true; el.classList.add("drag");
        const cx = e.clientX;
        const others = items().filter(x => x !== el);
        const after = others.find(x => { const r = x.getBoundingClientRect(); return cx < r.left + r.width / 2; });
        if ((after && el.nextElementSibling !== after) || (!after && box.lastElementChild !== el))
          flip(() => box.insertBefore(el, after || null));
        tx = e.clientX - grab - (box.getBoundingClientRect().left + el.offsetLeft);   // offsetLeft ignores transforms
        el.style.transform = `translateX(${tx}px) scale(1.06)`;
      };
      const up = async () => {
        el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", up); el.removeEventListener("pointercancel", up);
        if (!moved) return;
        el.classList.remove("drag"); el.style.transform = "";
        el.animate([{ transform: `translateX(${tx}px) scale(1.06)` }, { transform: "none" }], { duration: 380, easing: "cubic-bezier(.2,.9,.25,1.2)" });
        const shown = items().map(x => x.dataset.k);
        const full = VG.prefs.order[g] || [], hidden = full.filter(k => !shown.includes(k));
        await this.save(g, [...shown, ...hidden]);
      };
      el.addEventListener("pointermove", move); el.addEventListener("pointerup", up); el.addEventListener("pointercancel", up);
    }));
  },
  async save(g, list) {
    const r = await VG.api("/api/prefs", { order: { [g]: list } }).catch(() => null);
    if (!r || r.ok === false) { VG.toast((r && r.error) || "Не сохранилось"); return; }
    VG.prefs.take(r);
    setTimeout(() => this.render(), 400);           // labels («по умолчанию», numbers) after the settle animation
    syncTabs();
    Object.values(GROUPS).forEach(gr => gr.render?.());
    if (g === "ai") VG.ccDefault?.();
  },
};

VG.openSettings = async function () {
  $("settings").classList.remove("hidden");
  VG.stab.set(VG.stab.cur, true);
  await VG.prefs.refresh();
  VG.order.render();
  requestAnimationFrame(() => VG.stab.pill(true));
  VG.update.load();
  VG.devs.load();
  VG.hub.load();
  VG.figma.load();
  VG.chats.load();
  VG.perms.hint = {};
  VG.perms.load();
  try {
    if (VG.modes.ve?.fillSettings) VG.modes.ve.fillSettings(await VG.api("/ve/api/settings"));
    VG.modes.ve?.rescanSkills?.();
  } catch {}
};

(function bindPrefsAsk() {
  const hide = () => $("prefs-ask").classList.add("hidden");
  $("prefs-askX").onclick = hide;
  $("prefs-askLater").onclick = hide;
  $("prefs-askGo").onclick = () => VG.prefs.install("vc");
  $("prefs-ask").addEventListener("click", e => { if (e.target === $("prefs-ask")) hide(); });
  $("vc-needDl")?.addEventListener("click", () => VG.prefs.install("vc"));
})();
})();
