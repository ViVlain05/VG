/* «Диски» (DISK): the server, Yandex Disk, this computer, Google Drive — like Finder: folders as icons or a list, pinned folders on
   the left, one or two windows side by side (Dima, 2026-12-25). Drag a file onto a tab: that disk opens under the cursor, drop it into
   any folder. Same disk = move, another disk = copy. A double click looks at the file (fileview.js). app/disks.py does the work. */
(() => {
const root = document.getElementById("dk-root");
const { esc, fmtSize, toast } = VG, api = (p, b) => VG.api("/api/disks" + p, b);
const ls = (k, v) => { try { return v === undefined ? JSON.parse(localStorage.getItem("vg.dk." + k)) : localStorage.setItem("vg.dk." + k, JSON.stringify(v)); } catch { return null; } };
const S = (p) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${p}</svg>`;
const IC = {
  server: S('<rect x="4" y="4" width="16" height="7" rx="2"/><rect x="4" y="13" width="16" height="7" rx="2"/><path d="M8 7.5h.01M8 16.5h.01"/>'),
  yandex: S('<path d="M7 18a4.5 4.5 0 0 1-.4-9A6 6 0 0 1 18 10.6 3.8 3.8 0 0 1 17.5 18z"/>'),
  google: S('<path d="M9 4h6l6 10.5-3 5.5H6l-3-5.5z"/><path d="M9 4l6 10.5M15 4L6 20M3 14.5h18"/>'),
  local: S('<rect x="4" y="5" width="16" height="11" rx="2"/><path d="M2.5 19.500h19"/>'),
  side: S('<rect x="3" y="5" width="18" height="14" rx="3"/><path d="M9 5v14"/>'), split: S('<rect x="3" y="5" width="18" height="14" rx="3"/><path d="M12 5v14"/>'),
  plus: S('<path d="M3 8a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M12 11v5M9.5 13.5h5"/>'), grid: S('<rect x="4" y="4" width="6.500" height="6.500" rx="1.600"/><rect x="13.500" y="4" width="6.500" height="6.500" rx="1.600"/><rect x="4" y="13.500" width="6.500" height="6.500" rx="1.600"/><rect x="13.500" y="13.500" width="6.500" height="6.500" rx="1.600"/>'),
  list: S('<path d="M8.500 6.500H20M8.500 12H20M8.500 17.500H20M4.500 6.500h.01M4.500 12h.01M4.500 17.500h.01"/>'), sort: S('<path d="M7 5v14M4 16l3 3 3-3M13 7h7M13 12h5M13 17h3"/>'), find: S('<circle cx="11" cy="11" r="6"/><path d="M15.500 15.500L20 20"/>'),
  back: S('<path d="M14.500 6l-6 6 6 6"/>'), fwd: S('<path d="M9.500 6l6 6-6 6"/>'), again: S('<path d="M19 12a7 7 0 1 1-2-5l2 2"/><path d="M19 4v5h-5"/>'), down: S('<path d="M12 4v11M7 10l5 5 5-5M5 20h14"/>'),
  pen: S('<path d="M5 19l1-4L16 5l3 3L9 18z"/>'), del: S('<path d="M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12"/>'), pin: S('<path d="M9 4h6l-1 6 3.500 3.500h-11L10 10z"/><path d="M12 13.500V20"/>'), link: S('<path d="M10 14a4 4 0 0 0 5.700 0l3-3A4 4 0 0 0 13 5.300l-1 1M14 10a4 4 0 0 0-5.700 0l-3 3A4 4 0 0 0 11 18.700l1-1"/>'),
  gmy: S('<path d="M4 7a2 2 0 0 1 2-2h4l2 2h6a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/>'), gshared: S('<circle cx="9" cy="9" r="3.200"/><path d="M3 19a6 6 0 0 1 12 0M16 6.200a3 3 0 0 1 0 5.600M18 14.500a5.500 5.500 0 0 1 3 4.500"/>'), gteam: S('<rect x="4" y="9" width="16" height="10" rx="2"/><path d="M8 9V6h8v3M12 13v2"/>'),
  grecent: S('<circle cx="12" cy="12" r="8"/><path d="M12 7.500V12l3 2"/>'), gstar: S('<path d="M12 4.500l2.300 4.700 5.200.8-3.800 3.700.9 5.100L12 16.300l-4.600 2.500.9-5.100L4.500 10l5.200-.8z"/>'), groom: S('<path d="M5 19V11M12 19V5M19 19v-5"/>'),
  x: S('<path d="M7 7l10 10M17 7L7 17"/>'), undo: S('<path d="M8 5L4 9l4 4"/><path d="M4 9h9.500a5 5 0 0 1 0 10H9"/>'),
};
const FOLD = `<svg class="dk-fold" viewBox="0 0 100 84"><path class="b" d="M2 13a9 9 0 0 1 9-9h20c4 0 6.500 1.200 9 3.600l3.200 3c2 1.900 3.800 2.600 6.500 2.600H89a9 9 0 0 1 9 9v26H2z"/><path class="f" d="M2 29a9 9 0 0 1 9-9h78a9 9 0 0 1 9 9v42a9 9 0 0 1-9 9H11a9 9 0 0 1-9-9z"/><path class="h" d="M11 20.700h78"/><path class="l" d="M2 69.500h96M2 73.500h96"/></svg>`;
const ext = (n) => /\.([^.]{1,5})$/.exec(n)?.[1] || "";
const PAPER = (n) => `<span class="dk-paper"><svg viewBox="0 0 64 80"><path class="p" d="M8 4h32l18 18v48a6 6 0 0 1-6 6H8a6 6 0 0 1-6-6V10a6 6 0 0 1 6-6z"/><path class="c" d="M40 4l18 18H45a5 5 0 0 1-5-5z"/></svg><b>${esc(ext(n).toUpperCase())}</b></span>`;
const icon = VG.dkIcon = (x) => x.dir && !x.whole ? FOLD : PAPER(x.name);
const pic = (x) => !x.dir && ["image", "video"].includes(VG.fview.kind(x.name)) && !/\.svg$/i.test(x.name);
const join = (d, n) => (d === "/" ? "/" : d + "/") + n, parent = (p) => p.replace(/\/[^/]*$/, "") || "/", last = (p) => p.replace(/\/$/, "").split("/").pop();
const when = (t) => t ? new Date(t * 1000).toLocaleDateString("ru-RU", { day: "numeric", month: "short", year: new Date(t * 1000).getFullYear() === new Date().getFullYear() ? undefined : "numeric" }).replace(" г.", "") : "";
/* «569 ГБ из 1 ТБ»: no small numbers here, the exact ones are in the disk's settings */
const room = (b) => b >= 1e12 ? String(Math.round(b / 1e12 * 2) / 2 || 1).replace(".", ",") + " ТБ" : b >= 1e9 ? Math.round(b / 1e9) + " ГБ" : fmtSize(b) || "0 ГБ";
const exact = (b) => (b / 1e9).toLocaleString("ru-RU", { maximumFractionDigits: 1 }) + " ГБ";
let disks = [], home = "/", win = false, panes = [], split = !!ls("split"), side = ls("side") !== false, pins = ls("pins"), active = 0, jobs = [], timer = 0, gwait = 0, built = false, drag = null, menu = null, links = null;
const D = (id) => disks.find(d => d.id === id) || {};
const KNOWN = { Downloads: "Загрузки", Desktop: "Рабочий стол", Documents: "Документы", Movies: "Фильмы", Videos: "Видео", Pictures: "Изображения", Music: "Музыка", Applications: "Программы", Users: "Пользователи", Volumes: "Диски", Public: "Общие" };
const label = (d, p, n = last(p)) => d === "local" ? (p === home ? "Домашняя папка" : KNOWN[n] && (parent(p) === home || parent(p) === "/") ? KNOWN[n] : n) : n;

const start = (d) => d === "local" ? home : d === "google" ? "/Мой диск" : "/";
/* Google's own places, as in its left column */
const GO = [["Мой диск", "gmy"], ["Доступные мне", "gshared"], ["Общие диски", "gteam"], ["По ссылке", "link"], ["Недавние", "grecent"], ["Помеченные", "gstar"], ["Хранилище", "groom"]];
function Pane(i) {
  const p = { i, d: ls("d" + i) || (i ? "yandex" : "server"), at: ls("at" + i) || {}, view: ls("view" + i) || "grid", sort: ls("sort" + i) || "name", all: [], items: [], q_: "", sp: null, sel: new Set(), last: null, seq: 0, back: [], fwd: [], el: document.createElement("div") };
  p.el.className = "dk-pane"; p.el.dataset.i = i;
  p.el.innerHTML = `<div class="dk-tabs"></div><div class="dk-bar"></div><div class="dk-list" tabindex="0"></div><button class="dk-foot"></button>`;
  p.q = (c) => p.el.querySelector(c);
  p.path = () => p.at[p.d] || start(p.d);
  return p;
}
const chosen = (p) => p.items.filter(x => p.sel.has(x.name));
const file = (p, x) => ({ d: p.d, p: join(p.path(), x.name), name: x.name, size: x.size });
function tabs(p) {
  p.q(".dk-tabs").innerHTML = (p.i ? "" : `<button class="dk-ib${side ? " on" : ""}" data-a="side" title="Закреплённые папки">${IC.side}</button>`)
    + disks.map(d => `<button class="dk-tab${d.id === p.d ? " on" : ""}${d.on ? "" : " off"}" data-d="${d.id}" title="${d.name}">${IC[d.id]}<span>${d.name}</span></button>`).join("")
    + (p.i === (split ? 1 : 0) ? `<button class="dk-ib dk-split${split ? " on" : ""}" data-a="split" title="Два окна рядом">${IC.split}</button>` : "");
}
const B = (a, t, ic = a, more = "") => `<button class="dk-ib" data-a="${a}" title="${t}"${more}>${IC[ic]}</button>`;
function bar(p) {
  const n = p.sel.size, one = n === 1, nav = B("back", "Назад", "back", p.back.length ? "" : " disabled") + B("fwd", "Вперёд", "fwd", p.fwd.length ? "" : " disabled"), had = document.activeElement === p.q(".dk-find input");
  let h = nav;
  if (p.sp === "links") h += `<div class="dk-crumbs"><button data-p="/">Ссылки клиентам</button></div>`;
  else if (!D(p.d).on) h = "";
  else if (p.sp === "trash") h += `<div class="dk-crumbs"><button>Корзина</button></div>` + (n ? `<button class="btn ghost" data-a="restore">Вернуть</button><button class="btn ghost" data-a="purge">Удалить совсем</button>` : p.all.length ? `<button class="btn ghost" data-a="empty">Очистить</button>` : "");
  else {
    let parts = p.path().split("/").filter(Boolean), base = "", c = [`<button data-p="${p.d === "local" && !win ? "/" : "/"}">${esc(D(p.d).name || "")}</button>`];
    if (p.d === "local" && (p.path() + "/").startsWith(home + "/")) { c.push(`<button data-p="${esc(home)}">${esc(last(home))}</button>`); base = home; parts = p.path().slice(home.length).split("/").filter(Boolean); }
    c = c.concat(parts.map((x, k) => { const q = base + "/" + parts.slice(0, k + 1).join("/"); return `<button data-p="${esc(q)}">${esc(label(p.d, q))}</button>`; })).join("<i>/</i>");
    h += `<div class="dk-crumbs">${c}</div>` + (n ? (p.d !== "local" ? B("get", "Скачать на компьютер", "down") : "") + (one ? B("ren", "Переименовать", "pen") : "") + B("del", "Удалить", "del") + `<s></s>` : "")
      + `<label class="dk-find${p.q_ ? " on" : ""}" title="Найти в этой папке">${IC.find}<input value="${esc(p.q_)}" spellcheck="false"></label>` + B("sort", "Порядок", "sort") + B("view", p.view === "grid" ? "Списком" : "Значками", p.view === "grid" ? "list" : "grid") + B("new", "Новая папка", "plus") + B("again", "Обновить", "again");
  }
  p.q(".dk-bar").innerHTML = h; const c = p.q(".dk-crumbs"); if (c) c.scrollLeft = 1e5;
  if (had) { const f = p.q(".dk-find input"); f?.focus(); f?.setSelectionRange(99, 99); }
}
function order(p) {
  const q = p.q_.trim().toLowerCase(), by = { name: () => 0, date: (a, b) => b.mtime - a.mtime, size: (a, b) => b.size - a.size, kind: (a, b) => ext(a.name).localeCompare(ext(b.name)) }[p.sort];
  p.items = p.all.filter(x => !q || x.name.toLowerCase().includes(q)); if (p.sp !== "trash" && !p.keep) p.items.sort((a, b) => (b.dir - a.dir) || by(a, b) || 0);
}
function rows(p) {
  const L = p.q(".dk-list"), top = L.scrollTop; order(p); L.classList.toggle("grid", p.view === "grid" && !p.sp);
  const im = (x, w) => pic(x) && !p.sp ? `<img loading="lazy" decoding="async" alt="" src="/api/disks/pic?d=${p.d}&p=${encodeURIComponent(join(p.path(), x.name))}&w=${w}&t=${Math.round(x.mtime)}">` : "";
  L.innerHTML = p.sp === "links" ? (p.all.length ? p.all.map((x, k) => `<div class="dk-row" data-k="${k}"><i class="dk-ic">${PAPER(x.name)}</i><span class="n" title="${esc(x.p)}">${esc(x.name)}${x.gone ? " · файла больше нет" : ""}</span><span class="s">${x.new ? `<em>${x.new}</em>` : ""}${x.notes ? "комм.: " + x.notes : ""}</span><span class="t"><button data-lk="copy" title="Скопировать ссылку">${IC.link}</button><button data-lk="close" title="Закрыть доступ">${IC.x}</button></span></div>`).join("") : `<div class="dk-empty">Открой видео и нажми «Ссылка клиенту»</div>`)
    : p.items.length ? p.items.map((x, k) => `<div class="dk-row${p.sel.has(x.id || x.name) ? " on" : ""}" data-k="${k}"><i class="dk-ic">${icon(x)}${im(x, p.view === "grid" ? 256 : 96)}</i><span class="n" title="${esc(x.name + (x.who ? "\nОткрыл доступ: " + x.who : ""))}"><span>${esc(p.sp ? x.name : label(p.d, join(p.path(), x.name)))}</span></span><span class="s">${(x.dir || x.doc) && !x.size ? "" : fmtSize(x.size)}</span><span class="t">${p.sp ? (x.left == null ? "" : x.left > 0 ? "ещё " + x.left + " дн." : "сегодня") : when(x.mtime)}</span></div>`).join("")
    : `<div class="dk-empty">${p.sp === "trash" ? "Корзина пуста" : p.q_ ? "Ничего не нашлось" : "Пусто. Перетащи сюда файлы"}</div>`;
  L.querySelectorAll("img").forEach(i => { i.onload = () => i.parentElement.classList.add("pic"); i.onerror = () => i.remove(); if (i.complete && i.naturalWidth) i.onload(); });
  L.scrollTop = top;
}
const idOf = (x) => x.id || x.name;
function paintSel(p) { p.q(".dk-list").querySelectorAll(".dk-row").forEach(r => { const x = p.items[+r.dataset.k]; r.classList.toggle("on", !!x && p.sel.has(idOf(x))); }); bar(p); }
function gate(p) {
  const d = D(p.d), L = p.q(".dk-list"); p.all = p.items = []; p.sel.clear(); p.sp = null; bar(p); p.q(".dk-foot").textContent = ""; L.classList.remove("grid");
  L.innerHTML = p.d === "server" ? `<div class="dk-gate">${IC.server}<b>Место на сервере</b><p>Введи код, который дал владелец сервера</p><button class="btn primary" data-a="pair">Ввести код</button></div>`
    : p.d === "google" && d.can ? (p.login ? `<div class="dk-gate">${IC.google}<b>Войди в браузере</b><p>Страница Google уже открыта. Когда закончишь, диск появится здесь сам</p><button class="btn ghost" data-a="glogin">Открыть страницу ещё раз</button></div>`
      : `<div class="dk-gate">${IC.google}<b>Google Диск</b><p>Вход идёт на странице Google. Доступ хранится только на этом компьютере</p><button class="btn primary" data-a="glogin">Войти</button></div>`)
    : p.d === "google" || !d.can ? `<div class="dk-gate">${IC[p.d]}<b>${p.d === "google" ? "Google Диск" : "Яндекс Диск"}</b><p>Скоро появится</p></div>`
    : p.login ? `<div class="dk-gate">${IC.yandex}<b>Вставь код с Яндекса</b><p>Он на странице, которая открылась в браузере</p><input class="dk-code" autocomplete="off" spellcheck="false" placeholder="Код"><button class="btn primary" data-a="code">Подключить</button><button class="btn ghost" data-a="login">Открыть страницу ещё раз</button></div>`
    : `<div class="dk-gate">${IC.yandex}<b>Яндекс Диск</b><p>Вход идёт на странице Яндекса. Доступ хранится только на этом компьютере</p><button class="btn primary" data-a="login">Войти</button></div>`;
  L.querySelector(".dk-code")?.focus();
}
async function load(p, quiet) {
  tabs(p); drawSide();
  if (p.sp !== "links" && !D(p.d).on) return gate(p);
  p.login = false;
  const seq = ++p.seq, d = p.d, at = p.path(), sp = p.sp;
  if (!quiet) { p.sel.clear(); p.all = p.items = []; p.q_ = ""; bar(p); p.q(".dk-list").innerHTML = `<div class="dk-empty"><div class="spin"></div></div>`; }
  const r = await (sp === "links" ? api("/share", { op: "list" }) : sp === "trash" ? api("/trash", { d }) : api("/list", { d, p: at })).catch(() => ({ ok: false, error: "Не получилось открыть" }));
  if (seq !== p.seq) return;
  if (!r.ok) {
    await state(); if (!sp && !D(d).on) return load(p);
    if (!sp && at !== "/" && /больше нет|не папка/i.test(r.error)) { p.at[d] = parent(at); return load(p); }
    if (quiet) return;
    p.q(".dk-list").innerHTML = `<div class="dk-empty">${esc(r.error)}<button class="btn ghost" data-a="again">Ещё раз</button></div>`; return;
  }
  if (quiet && p.q(".dk-row input")) return;                              // a name is being typed
  const same = quiet && JSON.stringify(r.items) === JSON.stringify(p.raw); p.raw = r.items; p.keep = r.keep; p.days = r.days; p.fixed = r.fixed;
  p.all = sp === "links" ? r.items.map(x => ({ ...x, name: last(x.p) })) : r.items.slice(); p.sel = new Set([...p.sel].filter(n => p.all.some(x => idOf(x) === n)));
  if (!same) { rows(p); bar(p); }
  if (!sp) { ls("at" + p.i, p.at); ls("d" + p.i, p.d); }
  if (sp === "links") return p.q(".dk-foot").textContent = "";
  const s = await api("/space", { d }).catch(() => null);
  if (seq === p.seq && s?.ok) { p.space = s; p.q(".dk-foot").innerHTML = `<div class="dk-sp"><i style="width:${Math.min(100, s.used / (s.quota || 1) * 100)}%"></i></div><span>${room(s.used)}${s.endless ? "" : " из " + room(s.quota)}</span>`; }
}
const spot = (p) => ({ d: p.d, at: p.path(), sp: p.sp });
function jump(p, to) { p.d = to.d; if (to.at) p.at[to.d] = to.at; p.sp = to.sp || null; p.sel.clear(); p.login = false; load(p); }
function visit(p, to) { const h = spot(p); if (h.d === to.d && (to.at || p.path()) === h.at && (to.sp || null) === (h.sp || null)) return; p.back.push(h); p.back.splice(0, p.back.length - 60); p.fwd = []; jump(p, to); }
const go = (p, at) => visit(p, { d: p.d, at });
const shown = () => panes.slice(0, split ? 2 : 1);
const refresh = (d) => shown().forEach(p => p.d === d && load(p, true));
async function state() { const r = await api("").catch(() => null); if (r?.ok) { disks = r.disks; home = r.home || "/"; win = r.win; if (!pins) { pins = [["Downloads"], ["Desktop"], [win ? "Videos" : "Movies"]].map(([n]) => ({ d: "local", p: home + "/" + n })); } } }
function layout() { root.classList.toggle("two", split); root.classList.toggle("side", side); panes[1].el.classList.toggle("hidden", !split); if (!split) active = 0; shown().forEach(tabs); drawSide(); }

/* ---------- pinned folders ---------- */
function drawSide() {
  const p = panes[active], a = root.querySelector(".dk-side"); if (!a || !p) return;
  const g = p.d === "google" && D("google").on;
  a.innerHTML = (g ? `<div class="dk-sh">Google Диск</div><div class="dk-g">${GO.map(([n, i]) => `<button class="dk-pin${!p.sp && (p.path() + "/").startsWith("/" + n + "/") ? " on" : ""}" data-g="/${n}">${IC[i]}<span>${n}</span></button>`).join("")}<button class="dk-pin" data-glink>${IC.plus}<span>Открыть ссылку</span></button><button class="dk-pin" data-gpc>${IC.local}<span>Мой компьютер</span></button></div>` : "")
    + `<div class="dk-sh">Закреплённые</div><div class="dk-pins">${(pins || []).map((x, k) => `<button class="dk-pin${!p.sp && p.d === x.d && p.path() === x.p ? " on" : ""}" data-k="${k}" title="${esc(NAME[x.d] + " · " + x.p)}">${FOLD}<span>${esc(label(x.d, x.p) || NAME[x.d])}</span><u data-unpin title="Открепить">${IC.x}</u></button>`).join("")}<div class="dk-ph">Перетащи папку сюда</div></div>
    <div class="dk-sb"><button class="dk-pin${p.sp === "trash" ? " on" : ""}" data-go="trash">${IC.del}<span>Корзина</span></button>${D("server").on ? `<button class="dk-pin${p.sp === "links" ? " on" : ""}" data-go="links">${IC.link}<span>Ссылки клиентам</span>${links ? `<em>${links}</em>` : ""}</button>` : ""}</div>`;
}
const savePins = () => { ls("pins", pins); drawSide(); };
function pin(d, paths, n = pins.length) { for (const p of paths) if (!pins.some(x => x.d === d && x.p === p)) pins.splice(n++, 0, { d, p }); if (!side) { side = true; ls("side", true); layout(); } savePins(); }
async function news() { if (!D("server").on) return; const r = await api("/share", { op: "list" }).catch(() => null); if (r?.ok) { const n = r.items.reduce((s, x) => s + x.new, 0); if (n !== links) { links = n; drawSide(); } } }

/* ---------- transfers ---------- */
async function poll() {
  const r = await api("/jobs").catch(() => null); if (!r) return;
  const was = new Map(jobs.map(j => [j.id, j]));
  r.jobs.forEach(j => {
    const o = was.get(j.id), t = performance.now();
    j.t = t; j.v = o?.v || 0;
    if (o && j.state === "run") { const v = (j.done - o.done) / ((t - o.t) / 1000); if (v >= 0) j.v = o.v ? o.v * .85 + v * .15 : v; }
    if (o && j.state === "run" && j.i > o.i && j.i > 1) refresh(j.to);
    if (j.state !== "run" && (!o || o.state === "run")) {
      refresh(j.to); if (j.cut) refresh(j.from);
      if (o && VG.mode !== "dk") toast(j.state === "done" ? "Скопировано: " + j.title : j.error || "Передача остановлена");
      if (j.state !== "error") setTimeout(() => { root.querySelector(`.dk-job[data-id="${j.id}"]`)?.classList.add("bye"); setTimeout(() => api(`/jobs/${j.id}/hide`, {}).then(poll), 320); }, j.state === "done" ? 1500 : 300);       // done = gone by itself
    }
  });
  jobs = r.jobs; drawJobs();
  clearTimeout(timer);
  if (jobs.some(j => j.state === "run")) timer = setTimeout(poll, 700);
}
const NAME = { server: "Сервер", yandex: "Яндекс", google: "Google", local: "Компьютер" };
const left = (s) => s < 60 ? "меньше минуты" : s < 3600 ? Math.round(s / 60) + " мин" : Math.floor(s / 3600) + " ч " + Math.round(s % 3600 / 60) + " мин";
function drawJobs() {
  const box = root.querySelector(".dk-jobs"); if (!box) return; box.classList.toggle("hidden", !jobs.length);
  const live = new Set(jobs.slice(-4).map(j => j.id)); box.querySelectorAll(".dk-job").forEach(e => live.has(e.dataset.id) || e.remove());
  jobs.slice(-4).forEach(j => {
    const pct = j.state === "done" ? 100 : j.total ? Math.min(100, j.done / j.total * 100) : 0;
    const st = j.state === "run" ? (j.wait ? j.wait : j.total ? `${fmtSize(j.done) || "0 КБ"} из ${fmtSize(j.total)}${j.v > 1e4 ? " · " + fmtSize(j.v) + "/с · " + left((j.total - j.done) / j.v) : ""}${j.n > 1 ? ` · файл ${j.i} из ${j.n}` : ""}` : "Готовлю…")
      : j.state === "done" ? "Готово" : j.state === "stopped" ? "Остановлено" : esc(j.error);
    let e = box.querySelector(`[data-id="${j.id}"]`);
    if (!e) { box.insertAdjacentHTML("beforeend", `<div class="dk-job" data-id="${j.id}"><div class="x"><b>${esc(j.title)}</b><span></span></div><div class="dk-sp"><i></i></div><div class="y"></div></div>`); e = box.lastElementChild; }
    e.className = `dk-job ${j.state}${j.wait ? " wait" : ""}${e.classList.contains("bye") ? " bye" : ""}`; e.querySelector("span").innerHTML = `${NAME[j.from]} → ${NAME[j.to]} · ${st}`; e.querySelector(".dk-sp i").style.width = pct + "%";
    const y = (j.state === "error" ? `<button class="btn ghost" data-j="again">Повторить</button>` : "") + (j.state === "done" ? "" : `<button class="dk-ib" data-j="${j.state === "run" ? "stop" : "hide"}" title="${j.state === "run" ? "Остановить" : "Убрать"}">${IC.x}</button>`), by = e.querySelector(".y"); if (by.dataset.s !== j.state) { by.dataset.s = j.state; by.innerHTML = y; }
  });
}
async function put(from, names, src, d, at) {                       // dropped: names of the folder src on disk `from` -> disk d, folder at
  const r = await api("/transfer", { from, paths: names.map(n => join(src, n)), to: d, p: at }).catch(() => ({ ok: false }));
  if (!r.ok) toast(r.error || "Не получилось");
  if (r.job) poll(); else refresh(from);
}

/* where to download: the system's folder window, opened at the folder of the last time. null = the person changed their mind */
VG.dkWhere = async () => {
  const pick = window.pywebview?.api?.pick_folder, dl = (win ? home.replace(/^\//, "") : home) + "/Downloads";
  if (!pick) return dl;
  const dir = await pick(ls("saveTo") || dl).catch(() => null); if (dir) ls("saveTo", dir);
  return dir || null;
};
const where = VG.dkFolder = (dir) => { const n = last(dir.replace(/\\/g, "/")); return KNOWN[n] || n || dir; };
/* ---------- actions ---------- */
async function act(p, a, b) {
  const s = p.items.filter(x => p.sel.has(idOf(x))), paths = s.map(x => join(p.path(), x.name));
  if (a === "split") { split = !split; ls("split", split); layout(); if (split) load(panes[1]); return; }
  if (a === "side") { side = !side; ls("side", side); return layout(); }
  if (a === "back" || a === "fwd") { const A = a === "back" ? p.back : p.fwd, Z = a === "back" ? p.fwd : p.back, to = A.pop(); if (to) { Z.push(spot(p)); jump(p, to); } return; }
  if (a === "up") return p.sp ? visit(p, { d: p.d }) : p.path() !== "/" && go(p, parent(p.path()));
  if (a === "again") return load(p);
  if (a === "view") { p.view = p.view === "grid" ? "list" : "grid"; ls("view" + p.i, p.view); rows(p); return bar(p); }
  if (a === "sort") return drop(b, [["name", "По имени"], ["date", "Сначала новые"], ["size", "Сначала большие"], ["kind", "По типу"]].map(([k, t]) => [k, t, p.sort === k]), (k) => { p.sort = k; ls("sort" + p.i, k); rows(p); });
  if (a === "pair") return VG.hub.openPair();
  if (a === "login") { const r = await api("/yandex/login", {}); if (!r.ok) return toast(r.error); p.login = true; return gate(p); }
  if (a === "code") {
    const r = await api("/yandex/code", { code: p.q(".dk-code").value });
    if (!r.ok) return toast(r.error);
    await state(); toast("Яндекс Диск подключён"); return shown().forEach(x => x.d === "yandex" ? load(x) : tabs(x));
  }
  if (a === "glogin") {
    const r = await api("/google/login", {}); if (!r.ok) return toast(r.error); p.login = true; gate(p);
    clearInterval(gwait); return gwait = setInterval(async () => {
      const w = await api("/google/wait", {}).catch(() => null); if (!w || w.wait) return; clearInterval(gwait);
      if (!w.on || w.error) { p.login = false; if (p.d === "google") gate(p); return toast(w.error || "Вход не закончен, попробуй ещё раз"); }
      await state(); toast("Google Диск подключён"); shown().forEach(x => x.d === "google" ? load(x) : tabs(x));
    }, 1200);
  }
  if (a === "glogout") { if (confirm("Выйти из Google Диска на этом компьютере?")) { await api("/google/logout", {}); await state(); panes.forEach(x => delete x.at.google); shown().forEach(x => load(x)); } return; }
  if (a === "gweb" && s.length === 1) { const r = await api("/google/web", { p: paths[0] }); return r.ok || toast(r.error); }
  if (a === "logout") { if (confirm("Выйти из Яндекс Диска на этом компьютере?")) { await api("/yandex/logout", {}); await state(); shown().forEach(x => load(x)); } return; }
  if (a === "new") return edit(p, null);
  if (a === "ren" && s.length === 1) return edit(p, s[0]);
  if (a === "pin") return pin(p.d, s.filter(x => x.dir).map(x => join(p.path(), x.name)));
  if (a === "open" && s.length === 1) return show(p, s[0]);
  if (a === "app" && s.length === 1) { const r = await api("/open", { d: p.d, p: paths[0] }); return r.ok || toast(r.error); }
  if (a === "finder" && s.length === 1) return api("/open", { d: "local", p: paths[0], show: true });
  if (a === "unpack" && s.length === 1) { toast("Распаковываю…"); const r = await api("/unpack", { d: p.d, p: paths[0] }).catch(() => ({})); toast(r.ok ? (r.job ? "Распаковал, загружаю папку" : "Готово: папка рядом с архивом") : r.error || "Не получилось распаковать"); poll(); return refresh(p.d); }
  if (a === "get" && s.length) { const dir = await VG.dkWhere(); if (dir === null) return; const r = await api("/download", { d: p.d, paths, dir }); toast(r.ok ? `Скачиваю в «${where(dir)}»` : r.error); return poll(); }
  if (a === "restore" || a === "purge" || a === "empty") {
    if (a !== "restore" && !confirm(a === "empty" ? `Очистить корзину (${p.all.length})?\n\nВернуть файлы будет нельзя.` : `Удалить совсем: ${s.length === 1 ? "«" + s[0].name + "»" : s.length + " шт."}?\n\nВернуть будет нельзя.`)) return;
    const r = await api("/trash", { d: p.d, what: a === "purge" ? "remove" : a, ids: s.map(x => x.id) }); if (!r.ok) toast(r.error); else if (a === "restore") toast("Вернул на место"); p.sel.clear(); return load(p, true).then(() => bar(p));
  }
  if (a === "del" && s.length) {
    const what = s.length === 1 ? `«${s[0].name}»` : `выбранное (${s.length})`;
    if (p.d === "google" && p.path() === "/По ссылке" ? !confirm(`Убрать ${what} из списка ссылок?\n\nСам файл останется у владельца.`) : !confirm(`Убрать ${what} в корзину?\n\n${p.d === "local" ? "Окажется в корзине компьютера." : "Можно вернуть в течение 30 дней."}`)) return;
    const r = await api("/delete", { d: p.d, paths }); if (!r.ok) toast(r.error);
    p.sel.clear(); refresh(p.d);
  }
}
function show(p, x) {
  if (x.dir && !x.whole) return go(p, join(p.path(), x.name));
  if (x.whole) return api("/open", { d: p.d, p: join(p.path(), x.name) }).then(r => r.ok || toast(r.error));
  if (x.web) return api("/google/web", { p: join(p.path(), x.name) }).then(r => r.ok || toast(r.error));
  VG.fview.open(file(p, x), { list: p.items.filter(y => !y.dir).map(y => file(p, y)) });
}
function edit(p, x) {                                              // a name typed right in its place
  const L = p.q(".dk-list"); let row;
  if (x) row = L.querySelector(`[data-k="${p.items.indexOf(x)}"]`);
  else { L.querySelector(".dk-empty")?.remove(); L.insertAdjacentHTML("afterbegin", `<div class="dk-row on"><i class="dk-ic">${FOLD}</i><span class="n"></span></div>`); row = L.firstElementChild; L.scrollTop = 0; }
  const n = row.querySelector(".n"), i = document.createElement("input"); i.value = x ? x.name : "Новая папка"; n.replaceChildren(i); i.focus();
  i.setSelectionRange(0, x && !x.dir && i.value.lastIndexOf(".") > 0 ? i.value.lastIndexOf(".") : i.value.length);
  let over = false;
  const end = async (save) => {
    if (over) return; over = true;
    const v = i.value.trim(); i.remove();
    if (save && v && v !== x?.name) { const r = await api(x ? "/rename" : "/mkdir", { d: p.d, p: x ? join(p.path(), x.name) : p.path(), name: v }); if (!r.ok) toast(r.error); if (x?.dir && r.path) { const a = join(p.path(), x.name); pins.forEach(q => { if (q.d === p.d && (q.p === a || q.p.startsWith(a + "/"))) q.p = r.path + q.p.slice(a.length); }); savePins(); } }
    p.sel.clear(); p.raw = null; await load(p, true);
  };
  i.onkeydown = (e) => { e.stopPropagation(); if (e.key === "Enter") end(true); if (e.key === "Escape") end(false); };
  i.onblur = () => end(true);
}
function pick(p, x, e) {
  const k = idOf(x);
  if (e.shiftKey && p.last != null) { const a = p.items.findIndex(y => idOf(y) === p.last), b = p.items.indexOf(x); p.sel = new Set(p.items.slice(Math.min(a, b), Math.max(a, b) + 1).map(idOf)); }
  else if (e.metaKey || e.ctrlKey) { p.sel.has(k) ? p.sel.delete(k) : p.sel.add(k); p.last = k; }
  else { p.sel = new Set([k]); p.last = k; }
  paintSel(p);
}
/* the interface scale is CSS zoom on <html>: some engines report rects unzoomed, so measure it */
const zoom = () => { const w = root.offsetWidth; return w ? root.getBoundingClientRect().width / w || 1 : 1; };
function closeMenu() { menu?.remove(); menu = null; }
function popup(html, x, y, cls = "") {
  closeMenu(); menu = document.createElement("div"); menu.className = "dk-menu " + cls; menu.innerHTML = html; root.appendChild(menu);
  const z = zoom(), r = root.getBoundingClientRect(); menu.style.left = Math.max(8, Math.min((x - r.left) / z, r.width / z - menu.offsetWidth - 8)) + "px"; menu.style.top = Math.max(8, Math.min((y - r.top) / z, r.height / z - menu.offsetHeight - 8)) + "px";
}
function drop(b, items, fn) {
  const r = b.getBoundingClientRect(); popup(items.map(([k, t, on]) => `<button data-m="${k}"${on ? ' class="on"' : ""}>${t}</button>`).join(""), r.left, r.bottom + 4); menu.onclick = (e) => { const k = e.target.dataset.m; if (k) { closeMenu(); fn(k); } };
}
function openMenu(p, x, e) {
  if (p.sp === "links") return;
  const n = p.sel.size, one = n === 1, z = x && !x.dir && VG.fview.kind(x.name) === "zip";
  const it = p.sp === "trash" ? [n && ["restore", "Вернуть на место"], n && ["purge", "Удалить совсем"], p.all.length && ["empty", "Очистить корзину"]]
    : [x && one && ["open", x.dir ? "Открыть" : "Посмотреть"], x && one && !x.dir && !x.web && ["app", "Открыть в программе"], x && one && p.d === "google" && !x.sec && ["gweb", "Открыть на сайте Google"], z && one && ["unpack", "Распаковать"], n && p.d !== "local" && ["get", "Скачать на компьютер"], x && one && p.d === "local" && ["finder", win ? "Показать в Проводнике" : "Показать в Finder"], one && ["ren", "Переименовать"], x?.dir && ["pin", "Закрепить слева"], ["new", "Новая папка"], n && ["del", "В корзину"]];
  const L = it.filter(Boolean); if (!L.length) return; popup(L.map(([a, t]) => `<button data-a="${a}">${t}</button>`).join(""), e.clientX, e.clientY);
  menu.onclick = (ev) => { const a = ev.target.dataset.a; if (a) { closeMenu(); act(p, a, root); } };
}
function settings(p, b) {                                          // the exact numbers and the trash: a click on «569 ГБ из 1 ТБ»
  const s = p.space; if (!s) return; const r = b.getBoundingClientRect(), srv = p.d === "server";
  popup(`<h4>${esc(D(p.d).name)}</h4><div><span>Занято</span><b>${exact(s.used)}</b></div>${s.endless ? "" : `<div><span>Свободно</span><b>${exact(Math.max(0, s.quota - s.used))}</b></div><div><span>Всего</span><b>${exact(s.quota)}</b></div>`}${s.trash ? `<div><span>В корзине</span><b>${exact(s.trash)}</b></div>` : ""}
    ${srv ? `<div><span>Хранить в корзине</span><select>${[7, 14, 30, 60].map(n => `<option value="${n}">${n} дней</option>`).join("")}</select></div>` : p.d === "yandex" ? `<div><span>Корзина</span><b>30 дней, так у Яндекса</b></div><button data-a="logout">Выйти из Яндекса</button>` : p.d === "google" ? `<div><span>Корзина</span><b>30 дней, так у Google</b></div>${s.mail ? `<div><span>Почта</span><b>${esc(s.mail)}</b></div>` : ""}<button data-a="glogout">Выйти из Google</button>` : ""}`, r.left + 20, r.top - 230, "set");
  const z = zoom(); menu.style.top = (r.top - root.getBoundingClientRect().top) / z - menu.offsetHeight - 6 + "px"; menu.onclick = (e) => { if (e.target.dataset.a) { closeMenu(); act(p, e.target.dataset.a); } };
  if (srv) { const c = menu.querySelector("select"); c.value = 30; api("/trash", { d: "server" }).then(t => { if (t.ok) { if (![7, 14, 30, 60].includes(t.days)) c.insertAdjacentHTML("beforeend", `<option value="${t.days}">${t.days} дней</option>`); c.value = t.days; } }); c.onchange = () => api("/trash", { d: "server", what: "days", days: +c.value }).then(t => toast(t.ok ? "Сохранил" : t.error)); }
}

function askLink(p, b) {                                           // a link a client has sent
  const r = b.getBoundingClientRect(); popup(`<h4>Ссылка от клиента</h4><input class="dk-gl" spellcheck="false" autocomplete="off" placeholder="https://drive.google.com/…"><button data-ok>Открыть</button>`, r.right + 6, r.top, "set");
  const m = menu, i = m.querySelector("input"); i.focus();
  const run = async () => { const u = i.value.trim(); if (!u) return; const a = await api("/google/link", { url: u }).catch(() => ({ error: "Не получилось открыть" })); if (!a.ok) return toast(a.error); if (menu === m) closeMenu(); p.sp = null; p.at.google === a.path ? load(p) : visit(p, { d: "google", at: a.path }); };
  m.onclick = (e) => { if (e.target.closest("[data-ok]")) run(); }; i.onkeydown = (e) => { e.stopPropagation(); if (e.key === "Enter") run(); if (e.key === "Escape") closeMenu(); };
}

/* ---------- dragging ---------- */
const paneAt = (el) => { const n = el?.closest?.(".dk-pane"); return n ? panes[+n.dataset.i] : null; };
function target(el) {                                              // what is under the cursor -> {p, d, at, el, tab, pin}
  const gg = el?.closest?.("[data-g]"); if (gg) return { side: true, d: "google", at: gg.dataset.g, el: gg };
  const pn = el?.closest?.(".dk-pin[data-k]"), pr = pn?.getBoundingClientRect(), pk = pr && (drag?.y - pr.top) / pr.height;
  if (pn && drag?.dirs && (pk < .25 || pk > .75)) return { side: true, pin: true, n: +pn.dataset.k + (pk > .5 ? 1 : 0), el: root.querySelector(".dk-pins") };       // between two = pin it here
  if (pn) { const x = pins[+pn.dataset.k]; return { side: true, d: x.d, at: x.p, el: pn }; }
  if (el?.closest?.(".dk-side")) return drag?.dirs || !drag ? { side: true, pin: true, el: root.querySelector(".dk-pins") } : null;
  const p = paneAt(el); if (!p) return null;
  const tab = el.closest(".dk-tab"); if (tab) return { p, tab: tab.dataset.d, el: tab };
  if (!D(p.d).on || p.sp) return null;
  const c = el.closest(".dk-crumbs [data-p]"); if (c) return { p, d: p.d, at: c.dataset.p, el: c };
  const row = el.closest(".dk-row"), x = row && p.items[+row.dataset.k];
  if (x?.dir && !x.whole && !(drag?.names && drag.d === p.d && drag.src === p.path() && drag.names.includes(x.name))) return { p, d: p.d, at: join(p.path(), x.name), el: row, dir: true };
  return { p, d: p.d, at: p.path(), el: p.q(".dk-list") };
}
function hover(t) {
  if (t?.el === drag.over) return;
  drag.over?.classList.remove("over"); clearTimeout(drag.spring);
  drag.over = t?.el; drag.t = t; if (!t) return;
  t.el.classList.add("over"); if (t.side) return;
  const open = t.tab ? (D(t.tab).on && (t.tab !== t.p.d || t.p.sp)) : (t.dir || (t.el.dataset.p && t.at !== t.p.path()));
  if (open) drag.spring = setTimeout(() => {                       // like Finder's spring-loaded folders
    if (t.tab) visit(t.p, { d: t.tab }); else go(t.p, t.at);
    drag.over = null; requestAnimationFrame(() => drag && hover(target(document.elementFromPoint(drag.x, drag.y))));
  }, t.tab ? 380 : 750);
}
function dragEnd(done) {
  const g = drag; if (!g) return; drag = null;
  clearTimeout(g.spring); cancelAnimationFrame(g.raf); g.over?.classList.remove("over"); g.ghost?.remove(); g.box?.remove(); root.classList.remove("dragging");
  const t = g.t;
  if (!done || !g.live || !t || g.box) return;
  if (t.pin) return pin(g.d, g.dirs.map(n => join(g.src, n)), t.n);
  if (t.tab) { const p = t.p; if (!D(t.tab).on) return visit(p, { d: t.tab }); if (t.tab !== p.d) visit(p, { d: t.tab }); return put(g.d, g.names, g.src, p.d, p.path()); }
  if (g.d === t.d && t.at === g.src) return;
  if (g.d === t.d && g.dirs?.some(n => t.at === join(g.src, n) || t.at.startsWith(join(g.src, n) + "/"))) return toast("Папку нельзя положить в саму себя");
  put(g.d, g.names, g.src, t.d, t.at);
}
function edgeScroll() {
  if (!drag?.live) return;
  const L = drag.box ? drag.L : drag.t?.p && drag.t.p.q(".dk-list"), r = L?.getBoundingClientRect();
  if (r && drag.x > r.left && drag.x < r.right) { if (drag.y < r.top + 34 && drag.y > r.top - 60) L.scrollTop -= 9; else if (drag.y > r.bottom - 34 && drag.y < r.bottom + 60) L.scrollTop += 9; }
  drag.raf = requestAnimationFrame(edgeScroll);
}
function marquee(e) {                                              // a frame drawn over an empty place picks what it touches
  const g = drag, L = g.L, z = zoom(), r = L.getBoundingClientRect(), x = (e.clientX - r.left) / z + L.scrollLeft, y = (e.clientY - r.top) / z + L.scrollTop;
  if (!g.live) { if (Math.hypot(e.clientX - g.x0, e.clientY - g.y0) < 5) return; g.live = true; g.box = document.createElement("div"); g.box.className = "dk-mq"; L.appendChild(g.box); g.had = new Set(e.shiftKey || e.metaKey || e.ctrlKey ? g.p.sel : []); edgeScroll(); }
  const a = Math.min(x, g.mx), b = Math.min(y, g.my), w = Math.abs(x - g.mx), h = Math.abs(y - g.my); g.box.style.cssText = `left:${a}px;top:${b}px;width:${w}px;height:${h}px`;
  const s = new Set(g.had), m = g.box.getBoundingClientRect(); L.querySelectorAll(".dk-row").forEach(q => { const c = q.getBoundingClientRect(); if (c.left < m.right && c.right > m.left && c.top < m.bottom && c.bottom > m.top) s.add(idOf(g.p.items[+q.dataset.k])); q.classList.toggle("on", s.has(idOf(g.p.items[+q.dataset.k]))); }); g.p.sel = s;
}

function build() {
  built = true;
  panes = [Pane(0), Pane(1)];
  root.insertAdjacentHTML("beforeend", `<div class="dk-main"><div class="dk-side"></div><div class="dk-panes"></div></div><div class="dk-jobs hidden"></div>`); panes.forEach(p => root.querySelector(".dk-panes").appendChild(p.el));
  root.addEventListener("selectstart", (e) => { if (!e.target.closest?.("input")) e.preventDefault(); });          // dragging a file must not select words
  root.addEventListener("dragstart", (e) => e.preventDefault());
  root.addEventListener("click", (e) => {
    const jb = e.target.closest("[data-j]"); if (jb) { const id = jb.closest(".dk-job").dataset.id; api(`/jobs/${id}/${jb.dataset.j}`, {}).then(poll); return; }
    const pn = e.target.closest(".dk-pin"); if (pn) {
      if (e.target.closest("[data-unpin]")) { pins.splice(+pn.dataset.k, 1); return savePins(); } const p = panes[active];
      if (pn.dataset.go === "trash") return p.d === "local" ? api("/trash", { d: "local" }) : D(p.d).on && visit(p, { d: p.d, sp: "trash" }); if (pn.dataset.go) return visit(p, { d: "server", sp: "links" });
      if (pn.dataset.g) return visit(p, { d: "google", at: pn.dataset.g }); if (pn.matches("[data-glink]")) return askLink(p, pn); if (pn.matches("[data-gpc]")) return visit(p, { d: "local", at: p.at.local || home });
      const x = pins[+pn.dataset.k]; return visit(p, { d: x.d, at: x.p });
    }
    const p = paneAt(e.target); if (!p) return;
    const t = e.target.closest(".dk-tab"); if (t) { if (t.dataset.d !== p.d || p.sp) visit(p, { d: t.dataset.d }); return; }
    const lk = e.target.closest("[data-lk]"); if (lk) { const x = p.all[+lk.closest(".dk-row").dataset.k]; if (lk.dataset.lk === "copy") { VG.copyText(x.link); toast("Ссылка скопирована"); } else if (confirm(`Закрыть доступ к «${x.name}»?\n\nСсылка у клиента перестанет работать.`)) api("/share", { op: "close", id: x.id }).then(() => load(p)); return; }
    if (e.target.closest(".dk-foot")) return settings(p, e.target.closest(".dk-foot"));
    const a = e.target.closest("[data-a]"); if (a) return act(p, a.dataset.a, a);
    const c = e.target.closest(".dk-crumbs [data-p]"); if (c && !p.sp) return go(p, c.dataset.p);
  });
  root.addEventListener("input", (e) => { if (e.target.matches(".dk-find input")) { const p = paneAt(e.target); p.q_ = e.target.value; e.target.parentElement.classList.toggle("on", !!p.q_); p.sel.clear(); rows(p); } });
  root.addEventListener("keydown", (e) => {
    if (e.target.matches(".dk-code")) { e.stopPropagation(); if (e.key === "Enter") act(paneAt(e.target), "code"); }
    if (e.target.matches(".dk-find input")) { e.stopPropagation(); if (e.key === "Escape") { const p = paneAt(e.target); p.q_ = ""; e.target.blur(); rows(p); bar(p); } }
  });
  root.addEventListener("dblclick", (e) => {
    const p = paneAt(e.target), r = e.target.closest(".dk-row"), x = r && !e.target.closest("input, button") && p.items[+r.dataset.k]; clearTimeout(p?.slow);
    if (p?.sp === "links" && r) { const l = p.all[+r.dataset.k]; return l.gone || VG.fview.open({ d: "server", p: l.p, name: l.name, size: 0 }); } if (x && !p.sp) show(p, x);
  });
  root.addEventListener("contextmenu", (e) => {
    const p = paneAt(e.target); e.preventDefault(); if (!p || p.sp !== "trash" && !D(p.d).on || !e.target.closest(".dk-list")) return;
    const r = e.target.closest(".dk-row"), x = r && p.items[+r.dataset.k];
    if (x && !p.sel.has(idOf(x))) p.sel = new Set([idOf(x)]); if (!x) p.sel.clear(); paintSel(p); openMenu(p, x, e);
  });
  root.addEventListener("pointerdown", (e) => {
    if (menu && !e.target.closest(".dk-menu")) closeMenu();
    const p = paneAt(e.target); if (!p) return; if (active !== p.i) { active = p.i; drawSide(); }
    if (e.button || e.target.closest("input, button")) return;
    if (document.activeElement?.matches?.(".dk-list input, .dk-find input")) document.activeElement.blur();
    const L = e.target.closest(".dk-list"), r = e.target.closest(".dk-row"), x = r && p.items[+r.dataset.k]; if (p.sp === "links") return;
    clearTimeout(p.slow);
    if (!x) { if (!L) return; if (p.sel.size && !(e.shiftKey || e.metaKey || e.ctrlKey)) { p.sel.clear(); paintSel(p); } const z = zoom(), q = L.getBoundingClientRect(); if (e.clientX < q.left + L.clientWidth * z) drag = { p, L, mq: true, x: e.clientX, y: e.clientY, x0: e.clientX, y0: e.clientY, mx: (e.clientX - q.left) / z + L.scrollLeft, my: (e.clientY - q.top) / z + L.scrollTop }; return; }
    const was = p.sel.has(idOf(x)), mod = e.shiftKey || e.metaKey || e.ctrlKey;
    if (!was || mod) pick(p, x, e); if (p.sp) return;
    drag = { p, x: e.clientX, y: e.clientY, x0: e.clientX, y0: e.clientY, one: was && !mod ? x : null, name: was && p.sel.size === 1 && !mod && !!e.target.closest(".n span") };
  });
  window.addEventListener("pointermove", (e) => {
    if (!drag) return; drag.x = e.clientX; drag.y = e.clientY;
    if (drag.mq) return marquee(e);
    if (!drag.live) {
      if (Math.hypot(e.clientX - drag.x0, e.clientY - drag.y0) < 6 || !drag.p.sel.size) return;
      const p = drag.p, s = chosen(p); if (!s.length) return dragEnd(false);
      Object.assign(drag, { live: true, d: p.d, src: p.path(), names: s.map(x => x.name), dirs: s.every(x => x.dir) ? s.map(x => x.name) : null }); getSelection()?.removeAllRanges();
      drag.ghost = document.createElement("div"); drag.ghost.className = "dk-ghost"; drag.ghost.innerHTML = `<i class="dk-ic">${icon(s[0])}</i><span>${esc(s[0].name)}</span>${s.length > 1 ? `<b>${s.length}</b>` : ""}`;
      root.appendChild(drag.ghost); root.classList.add("dragging"); edgeScroll();
    }
    const z = zoom(), r = root.getBoundingClientRect();
    drag.ghost.style.transform = `translate(${(e.clientX - r.left) / z + 12}px, ${(e.clientY - r.top) / z + 8}px)`;
    hover(target(document.elementFromPoint(e.clientX, e.clientY)));
  });
  window.addEventListener("pointerup", () => {
    if (!drag) return;
    if (drag.mq) { const g = drag; dragEnd(false); if (g.live) { g.p.last = [...g.p.sel][0]; bar(g.p); } return; }
    if (!drag.live) { const g = drag; drag = null; if (g.one) { g.p.sel = new Set([idOf(g.one)]); g.p.last = idOf(g.one); paintSel(g.p); if (g.name) g.p.slow = setTimeout(() => g.p.sel.size === 1 && g.p.sel.has(g.one.name) && !VG.fview.on && edit(g.p, g.one), 520); } return; }     // a second slow click on the name = rename
    dragEnd(true);
  });
  window.addEventListener("pointercancel", () => dragEnd(false));
  window.addEventListener("blur", () => dragEnd(false));
}
let finder = null;                                                  // files dragged in from Finder: remember where they are held
document.addEventListener("dragover", (e) => { if (VG.mode === "dk" && !VG.fb?.open) { const t = target(document.elementFromPoint(e.clientX, e.clientY)); if (t?.el !== finder?.el) { finder?.el?.classList.remove("over"); t?.el.classList.add("over"); } finder = t; } }, true);
VG.modes.dk = {
  poll,
  async onShow() { if (!built) build(); await state(); layout(); shown().forEach(p => load(p, p.all.length > 0)); poll(); news(); },
  onHide() { closeMenu(); dragEnd(false); },
  onDragOver(on) { root.classList.toggle("finder", on); if (!on) finder?.el?.classList.remove("over"); },
  async onDrop(paths) {
    root.classList.remove("finder"); finder?.el?.classList.remove("over");
    const t = finder, p = t?.p || panes[active], d = t?.tab || t?.d || p.d; if (t?.pin) return toast("Закрепить можно папку из списка справа");
    if (!D(d).on) return toast("Сначала подключи этот диск");
    const at = t && !t.tab ? t.at : p.at[d] || start(d); const r = await api("/upload", { d, p: at, paths }); if (!r.ok) toast(r.error); poll();
  },
  renderHistory(el) { el.innerHTML = `<div class="empty">Перетащи файл на вкладку другого диска: она откроется, и его можно положить в нужную папку. Между дисками файлы копируются, внутри одного переносятся. Двойной клик открывает файл</div>`; },
  reload() { if (built) state().then(() => { layout(); shown().forEach(p => load(p, true)); }); },
  onKey(e) {
    if (!built || VG.fview.on || /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || "") || document.querySelector(".modal:not(.hidden)")) return;
    const p = panes[active], arrow = { ArrowDown: 1, ArrowUp: -1, ArrowRight: 1, ArrowLeft: -1 }[e.key]; if (p.sp === "links") return;
    if (e.key === "Escape") { if (drag) dragEnd(false); else if (menu) closeMenu(); else if (p.sel.size) { p.sel.clear(); paintSel(p); } }
    else if ((e.metaKey || e.ctrlKey) && e.key === "ArrowUp") { e.preventDefault(); act(p, "up"); }
    else if ((e.metaKey || e.ctrlKey) && (e.key === "[" || e.key === "]")) { e.preventDefault(); act(p, e.key === "[" ? "back" : "fwd"); }
    else if ((e.metaKey || e.ctrlKey) && e.key === "ArrowDown" || e.key === " ") { e.preventDefault(); if (p.sel.size === 1 && !p.sp) { const x = chosen(p)[0]; if (e.key !== " " || !x.dir) show(p, x); } }
    else if (e.key === "Enter" && p.sel.size === 1 && !p.sp) { e.preventDefault(); act(p, "ren"); }
    else if (e.key === "Backspace" || e.key === "Delete") { e.preventDefault(); if (p.sel.size) act(p, p.sp ? "purge" : "del"); }
    else if ((e.metaKey || e.ctrlKey) && /^[aф]$/i.test(e.key)) { e.preventDefault(); p.sel = new Set(p.items.map(idOf)); paintSel(p); }
    else if (arrow) {
      e.preventDefault(); if (!p.items.length) return; const L = p.q(".dk-list"), g = L.classList.contains("grid"); if (!g && /Left|Right/.test(e.key)) return;
      const cols = g && /Up|Down/.test(e.key) ? Math.max(1, [...L.querySelectorAll(".dk-row")].findIndex((r, n, A) => n && r.offsetTop > A[0].offsetTop)) : 1;
      const i = p.items.findIndex(x => idOf(x) === p.last), k = i < 0 ? 0 : Math.max(0, Math.min(p.items.length - 1, i + arrow * cols)); p.last = idOf(p.items[k]); p.sel = new Set([p.last]); paintSel(p); p.q(`[data-k="${k}"]`)?.scrollIntoView({ block: "nearest" });
    }
  },
};
setInterval(() => VG.mode === "dk" && built && !document.hidden && !drag && !VG.fview.on && news(), 60000);
document.addEventListener("visibilitychange", () => { if (!document.hidden && VG.mode === "dk" && built && !VG.fview.on) shown().forEach(p => !p.q(".dk-row input") && load(p, true)); });
})();
