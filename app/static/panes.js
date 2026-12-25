/* TG · WEB (Dima, 2026-12-21): Telegram and a browser inside VG. The page draws the frame (a slim bar + an empty slot);
   the real web view is a native macOS view laid exactly over the slot (app/panes.py). One pane is on screen at a
   time: full size in its own mode, or beside the board («Рядом с доской» = SP split). The native view always sits
   above the page, so it steps aside while VG's own menus, drawer or dialogs are open.
   The browser has tabs: each tab is its own native view («web:<id>»), the strip shows what fits, ⌄ lists them all. */
(() => {
  const api = () => window.pywebview?.api;
  const ENGINES = {
    google: { name: "Google", q: "https://www.google.com/search?q=" },
    yandex: { name: "Яндекс", q: "https://yandex.ru/search/?text=" },
    ddg: { name: "DuckDuckGo", q: "https://duckduckgo.com/?q=" },
  };
  const SV = (d, extra = "") => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"${extra}>${d}</svg>`;
  const ICON = {
    back: SV('<path d="M15 5l-7 7 7 7"/>'),
    fwd: SV('<path d="M9 5l7 7-7 7"/>'),
    reload: SV('<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>'),
    stop: SV('<path d="M6 6l12 12M18 6L6 18"/>'),
    split: SV('<rect x="3" y="4.5" width="18" height="15" rx="3"/><path d="M12 4.5v15"/>'),
    full: SV('<path d="M9 4H4v5M15 4h5v5M9 20H4v-5M15 20h5v-5"/>'),
    close: SV('<path d="M6 6l12 12M18 6L6 18"/>'),
    x: SV('<path d="M7 7l10 10M17 7L7 17"/>'),
    plus: SV('<path d="M12 5v14M5 12h14"/>'),
    down: SV('<path d="M6 9l6 6 6-6"/>'),
    home: SV('<path d="M4 11l8-7 8 7v8.5a1 1 0 0 1-1 1h-4.5V15h-5v5.5H5a1 1 0 0 1-1-1z"/>'),
    tg: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M20.7 4.3 2.9 11.2c-1 .4-1 1.6.1 1.9l4.4 1.4 1.7 5.3c.2.7 1.1.9 1.6.4l2.5-2.3 4.6 3.4c.6.4 1.4.1 1.6-.6l3-14.7c.2-.9-.7-1.6-1.5-1.3zM9.6 14.1l-.4 3.6-1.3-4 9.1-6.2z"/></svg>',
    web: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c2.6 2.5 3.8 5.4 3.8 8.5s-1.2 6-3.8 8.5c-2.6-2.5-3.8-5.4-3.8-8.5s1.2-6 3.8-8.5z"/></svg>',
  };
  const engine = () => ENGINES[localStorage.getItem("vg.web.engine")] ? localStorage.getItem("vg.web.engine") : "";
  const recent = () => { try { return JSON.parse(localStorage.getItem("vg.web.recent") || "[]"); } catch { return []; } };
  const BLOCK = "body.sp-resizing, #drawer.open, .submenu.open, .modal:not(.hidden), .setup.open, .dlpop:not(.hidden), .cc-menu:not(.hidden), .sheet.open, .pv-menu, .dv.open, .fv";

  /* ---------- browser tabs (kept across starts) ---------- */
  const T = {
    list: (() => { try { const l = JSON.parse(localStorage.getItem("vg.web.tabs") || "[]"); return Array.isArray(l) && l.length ? l : null; } catch { return null; } })()
      || [{ id: "t1", url: "", title: "Новая вкладка" }],
    active: localStorage.getItem("vg.web.tab") || "",
    save() { localStorage.setItem("vg.web.tabs", JSON.stringify(this.list.map(t => ({ id: t.id, url: t.url, title: t.title })))); localStorage.setItem("vg.web.tab", this.active); },
    cur() { return this.list.find(t => t.id === this.active) || this.list[0]; },
  };
  if (!T.list.some(t => t.id === T.active)) T.active = T.list[0].id;
  const created = new Set();                 // native views that exist this run
  const paneOf = (f) => (f.name === "web" ? "web:" + T.cur().id : f.name);

  /* ---------- one frame (bar + slot) per place: view-tg, view-web, the SP split ---------- */
  function frame(el, opts) {
    el.innerHTML = `
      <div class="pv-tabs"><div class="pv-strip"></div><button class="pv-b sm" data-a="newtab" title="Новая вкладка  ⌘T">${ICON.plus}</button><button class="pv-b sm" data-a="alltabs" title="Все вкладки">${ICON.down}</button></div>
      <div class="pv-bar">
        <div class="pv-seg${opts.split ? "" : " hidden"}"><button data-p="tg" title="Telegram">${ICON.tg}<span>Telegram</span></button><button data-p="web" title="Браузер">${ICON.web}<span>Браузер</span></button></div>
        <button class="pv-b" data-a="back" title="Назад">${ICON.back}</button>
        <button class="pv-b" data-a="fwd" title="Вперёд">${ICON.fwd}</button>
        <button class="pv-b" data-a="reload" title="Обновить">${ICON.reload}</button>
        <button class="pv-b pv-home-b" data-a="home" title="Стартовая страница">${ICON.home}</button>
        <form class="pv-addr"><input spellcheck="false" autocomplete="off" placeholder="Поиск или адрес"></form>
        <div class="pv-title"></div>
        <button class="pv-b" data-a="${opts.split ? "full" : "split"}" title="${opts.split ? "Открыть на весь экран" : "Рядом с доской — перетаскивай на доску"}">${opts.split ? ICON.full : ICON.split}</button>
        ${opts.split ? `<button class="pv-b" data-a="close" title="Закрыть панель">${ICON.close}</button>` : ""}
        <i class="pv-prog"></i>
      </div>
      <div class="pv-ask hidden"><i></i><span></span><button data-ok="0">Не буду</button><button class="go" data-ok="1">Готово</button></div>
      <div class="pv-slot"><div class="pv-home hidden"></div><div class="pv-na hidden">Telegram и браузер работают в приложении VG на Mac</div><div class="pv-wait">Загружаю…</div></div>`;
    if (opts.cc) {
      el.classList.add("beside");
      el.querySelector(".pv-seg").classList.add("hidden");
      el.querySelector('[data-a="full"]').classList.add("hidden");
      const m = document.createElement("span"); m.className = "pv-cl hidden"; m.textContent = "Claude работает";
      el.querySelector(".pv-title").after(m);
    }
    el.querySelectorAll(".pv-ask button").forEach(b => b.onclick = () => { const id = asking?.id; asking = null; askPaint(); if (id) VG.api("/cc/api/web/answer", { id, ok: b.dataset.ok === "1" }).catch(() => {}); });
    const f = { el, split: !!opts.split, cc: !!opts.cc, name: opts.name, slot: el.querySelector(".pv-slot"), bar: el.querySelector(".pv-bar"),
      input: el.querySelector(".pv-addr input"), title: el.querySelector(".pv-title"), prog: el.querySelector(".pv-prog"),
      home: el.querySelector(".pv-home"), strip: el.querySelector(".pv-strip") };
    el.querySelector(".pv-addr").onsubmit = (e) => { e.preventDefault(); go(f, f.input.value); f.input.blur(); };
    f.input.onfocus = () => f.input.select();
    el.querySelectorAll(".pv-b").forEach(b => b.onclick = (e) => act(f, b.dataset.a, e));
    el.querySelectorAll(".pv-seg button").forEach(b => b.onclick = () => { localStorage.setItem("vg.split", b.dataset.p); f.name = b.dataset.p; open(f); });
    return f;
  }

  let cur = null;            // the frame on screen
  let shown = "";            // the native view that is up
  let last = "";             // last rect sent (fractions)
  let poll = 0, raf = 0, showT = 0, menu = null;

  function rectOf(f) {
    const r = f.slot.getBoundingClientRect(), W = innerWidth, H = innerHeight;
    return { x: r.left / W, y: r.top / H, w: r.width / W, h: r.height / H, ok: r.width > 40 && r.height > 40 };
  }
  const blocked = () => !!document.querySelector(BLOCK);
  const needsHome = (f) => f.name === "web" && !T.cur().url;

  function tabsHtml(f) {
    f.strip.innerHTML = T.list.map(t => `<div class="pv-tab${t.id === T.active ? " on" : ""}" data-t="${t.id}" title="${VG.esc(t.title || t.url || "Новая вкладка")}">
      <span>${VG.esc(t.title || (t.url ? t.url.replace(/^https?:\/\/(www\.)?/, "") : "Новая вкладка"))}</span><button data-x="${t.id}" title="Закрыть вкладку">${ICON.x}</button></div>`).join("");
    f.strip.querySelectorAll(".pv-tab").forEach(el => el.onclick = (e) => { if (!e.target.closest("[data-x]")) switchTab(el.dataset.t); });
    f.strip.querySelectorAll("[data-x]").forEach(b => b.onclick = () => closeTab(b.dataset.x));
    f.strip.querySelector(".pv-tab.on")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }

  function paint(f) {                         // the frame's look for its pane
    const web = f.name === "web";
    f.el.classList.toggle("is-web", web);
    f.el.classList.toggle("is-tg", !web);
    f.el.querySelector('[data-a="full"]')?.classList.toggle("hidden", f.cc || !VG.prefs.on(f.name));      // no tab of its own: nothing to open
    f.el.querySelectorAll(".pv-seg button").forEach(b => b.classList.toggle("on", b.dataset.p === f.name));
    if (!web) f.title.textContent = "Telegram";
    else { tabsHtml(f); if (document.activeElement !== f.input) f.input.value = T.cur().url || ""; }
    const na = !api()?.pane_show;
    f.el.querySelector(".pv-na").classList.toggle("hidden", !na);
    f.el.querySelector(".pv-wait").classList.toggle("hidden", na || needsHome(f));
    f.home.classList.toggle("hidden", na || !needsHome(f));
    if (needsHome(f)) renderHome(f);
    askPaint();
  }

  /* a sync loop while a pane is up: follows the slot (layout changes, the split divider, window resizes) */
  function tick() {
    raf = 0;
    if (!cur) return;
    const want = needsHome(cur) ? "" : paneOf(cur);
    const r = rectOf(cur);
    if (!want || !r.ok || blocked() || document.hidden) {
      if (shown) { api()?.pane_hide(""); shown = ""; last = ""; }
    } else {
      const key = [r.x, r.y, r.w, r.h].map(v => v.toFixed(4)).join(",");
      if (shown !== want) {
        if (shown) api()?.pane_hide(shown);
        shown = want; last = key;
        const url = created.has(want) ? "" : (cur.name === "web" ? T.cur().url : "");
        created.add(want);
        api()?.pane_show(want, r, url);
      } else if (key !== last) { last = key; api()?.pane_place(want, r); }
    }
    raf = requestAnimationFrame(tick);
  }

  async function refresh() {                    // url / title / back-forward / progress
    if (!cur || !api()?.pane_state || needsHome(cur)) return;
    const f = cur, name = paneOf(f), tab = f.name === "web" ? T.cur() : null;
    const s = await api().pane_state(name);
    if (cur !== f || paneOf(f) !== name || !s?.exists) return;
    f.el.querySelector(".pv-wait").classList.add("hidden");
    if (tab) {
      if (document.activeElement !== f.input) f.input.value = s.url || "";
      if ((s.url && s.url !== tab.url) || (s.title && s.title !== tab.title)) {
        tab.url = s.url || tab.url; tab.title = s.title || tab.title; T.save(); tabsHtml(f);
      }
      if (s.url && !s.loading) remember(s.url, s.title);
    }
    f.el.querySelector('[data-a="back"]').disabled = !s.back;
    f.el.querySelector('[data-a="fwd"]').disabled = !s.fwd;
    const rl = f.el.querySelector('[data-a="reload"], [data-a="stop"]');
    rl.innerHTML = s.loading ? ICON.stop : ICON.reload; rl.dataset.a = s.loading ? "stop" : "reload";
    rl.title = s.loading ? "Остановить" : "Обновить";
    f.prog.style.transform = `scaleX(${s.loading ? Math.max(0.08, s.progress) : 0})`;
    f.prog.classList.toggle("on", !!s.loading);
  }

  function remember(url, title) {
    if (!/^https?:/.test(url)) return;
    const list = recent().filter(x => x.url !== url);
    list.unshift({ url, title: title || url, t: Date.now() });
    localStorage.setItem("vg.web.recent", JSON.stringify(list.slice(0, 40)));
  }

  function toUrl(q) {
    q = String(q || "").trim();
    if (!q) return "";
    if (/^[a-z]+:\/\//i.test(q)) return q;
    if (/^[^\s]+\.[a-z]{2,}(\/\S*)?$/i.test(q) || /^localhost(:\d+)?(\/|$)/.test(q)) return "https://" + q;
    return (ENGINES[engine() || "google"]).q + encodeURIComponent(q);
  }
  function go(f, q) {
    const url = toUrl(q);
    if (!url || !api()?.pane_show) return;
    if (f.name !== "web") { api().pane_nav(f.name, "go", url); return; }
    const tab = T.cur(), name = paneOf(f);
    const fresh = !tab.url;
    tab.url = url; tab.title = tab.title === "Новая вкладка" ? q : tab.title; T.save();
    if (created.has(name)) api().pane_nav(name, "go", url);
    if (fresh) paint(f);                         // the home page steps aside; tick shows the view (loading the url if new)
    setTimeout(refresh, 300);
  }

  function switchTab(id) {
    if (T.active === id) return;
    T.active = id; T.save();
    if (cur?.name === "web") { paint(cur); refresh(); }
  }
  function newTab() {
    const t = { id: "t" + Date.now().toString(36), url: "", title: "Новая вкладка" };
    T.list.push(t); T.active = t.id; T.save();
    if (cur?.name === "web") paint(cur);
  }
  function closeTab(id) {
    const i = T.list.findIndex(t => t.id === id);
    if (i < 0) return;
    const name = "web:" + id;
    if (created.has(name)) { api()?.pane_close?.(name); created.delete(name); if (shown === name) { shown = ""; last = ""; } }
    T.list.splice(i, 1);
    if (!T.list.length) T.list.push({ id: "t" + Date.now().toString(36), url: "", title: "Новая вкладка" });
    if (T.active === id) T.active = (T.list[i] || T.list[i - 1] || T.list[0]).id;
    T.save();
    if (cur?.name === "web") paint(cur);
  }

  /* ⌄ — every tab in a list (the native view steps aside while it's open) */
  function tabMenu(f, btn) {
    closeMenu();
    const r = btn.getBoundingClientRect();
    menu = document.createElement("div");
    menu.className = "pv-menu";
    menu.innerHTML = `<div class="pvm-h">Вкладки · ${T.list.length}</div>` + T.list.map(t => `<div class="pvm-row${t.id === T.active ? " on" : ""}" data-t="${t.id}">
        <div><b>${VG.esc(t.title || "Новая вкладка")}</b><small>${VG.esc((t.url || "").replace(/^https?:\/\/(www\.)?/, "").split("/")[0] || "пустая")}</small></div>
        <button data-x="${t.id}" title="Закрыть">${ICON.x}</button></div>`).join("")
      + `<button class="pvm-new">${ICON.plus}<span>Новая вкладка</span></button>`;
    document.body.appendChild(menu);
    const w = 320;
    menu.style.left = Math.max(8, Math.min(innerWidth - w - 8, r.right - w)) + "px";
    menu.style.top = (r.bottom + 6) + "px";
    menu.querySelectorAll(".pvm-row").forEach(el => el.onclick = (e) => { if (e.target.closest("[data-x]")) return; switchTab(el.dataset.t); closeMenu(); });
    menu.querySelectorAll("[data-x]").forEach(b => b.onclick = () => { closeTab(b.dataset.x); tabMenu(f, btn); });
    menu.querySelector(".pvm-new").onclick = () => { closeMenu(); newTab(); };
    setTimeout(() => document.addEventListener("pointerdown", outside, true), 0);
  }
  function outside(e) { if (menu && !menu.contains(e.target) && !e.target.closest('[data-a="alltabs"]')) closeMenu(); }
  function closeMenu() { if (menu) { menu.remove(); menu = null; } document.removeEventListener("pointerdown", outside, true); }

  function act(f, a, e) {
    if (a === "split") { localStorage.setItem("vg.split", f.name); VG.switchMode("sp"); VG.panes.splitOpen(f.name); return; }
    if (a === "full") { const n = f.name; VG.panes.splitClose(); VG.switchMode(n); return; }
    if (a === "close") { if (f.cc) VG.panes.ccClose(true); else VG.panes.splitClose(); return; }
    if (a === "newtab") { newTab(); return; }
    if (a === "alltabs") { if (menu) closeMenu(); else tabMenu(f, e.currentTarget); return; }
    if (a === "home") { const t = T.cur(); t.url = ""; t.title = "Новая вкладка"; T.save(); paint(f); return; }
    api()?.pane_nav(paneOf(f), a);
    setTimeout(refresh, 120);
  }

  /* the start page (browser): first time — pick a search engine; then just a search box */
  function renderHome(f) {
    const e = engine();
    if (!e) {
      f.home.innerHTML = `<div class="pvh-card pvh-first"><div class="pvh-logo">${ICON.web}</div><h2>Браузер внутри VG</h2>
        <p>Ищи референсы и картинки — и перетаскивай их на доску. Какой поиск по умолчанию?</p>
        <div class="pvh-eng">${Object.entries(ENGINES).map(([k, v]) => `<button data-e="${k}">${v.name}</button>`).join("")}</div></div>`;
      f.home.querySelectorAll("[data-e]").forEach(b => b.onclick = () => { localStorage.setItem("vg.web.engine", b.dataset.e); renderHome(f); f.home.querySelector("input")?.focus(); });
      return;
    }
    f.home.innerHTML = `<div class="pvh-card"><div class="pvh-logo">${ICON.web}</div>
      <form class="pvh-q"><input placeholder="Искать в ${ENGINES[e].name} или ввести адрес" spellcheck="false" autocomplete="off"></form>
      <div class="pvh-eng small">${Object.entries(ENGINES).map(([k, v]) => `<button data-e="${k}" class="${k === e ? "on" : ""}">${v.name}</button>`).join("")}</div></div>`;
    const inp = f.home.querySelector("input");
    f.home.querySelector("form").onsubmit = (ev) => { ev.preventDefault(); go(f, inp.value); };
    f.home.querySelectorAll("[data-e]").forEach(b => b.onclick = () => { localStorage.setItem("vg.web.engine", b.dataset.e); renderHome(f); });
    setTimeout(() => { if (cur === f && document.activeElement?.tagName !== "INPUT") inp.focus(); }, 60);
  }

  function open(f, delay = 0) {
    cur = f;
    paint(f);
    clearTimeout(showT);
    if (shown && shown !== paneOf(f)) { api()?.pane_hide(shown); shown = ""; }
    last = "";
    showT = setTimeout(() => {                 // after the view's slide-in, so the native view doesn't fly over it
      if (cur !== f) return;
      if (!raf) raf = requestAnimationFrame(tick);
      clearInterval(poll); poll = setInterval(refresh, 600); refresh();
    }, delay);
  }
  function close() {
    cur = null; clearTimeout(showT); clearInterval(poll); poll = 0; closeMenu();
    if (raf) cancelAnimationFrame(raf); raf = 0;
    if (shown) api()?.pane_hide(""); shown = ""; last = "";
  }

  /* ---------- modes ---------- */
  const frames = {};
  const getFrame = (name) => frames[name] || (frames[name] = frame(document.querySelector(`#view-${name} .pv`), { name }));
  for (const name of ["tg", "web"]) {
    VG.modes[name] = {
      onShow() { open(getFrame(name), 650); },
      onHide() {
        close();
        const h = document.querySelector("#drawer .dhead h2"), c = document.getElementById("clearHist");
        if (h) h.textContent = "История";
        if (c) c.classList.remove("hidden");
      },
      renderHistory(el) {
        const h = document.querySelector("#drawer .dhead h2"), c = document.getElementById("clearHist");
        if (c) c.classList.add("hidden");
        if (name === "tg") { if (h) h.textContent = "Telegram"; el.innerHTML = `<p class="sp-hist">Вход и чаты сохраняются в VG. Картинки из Telegram перетаскивай на доску: кнопка «Рядом с доской» справа сверху.</p>`; return; }
        if (h) h.textContent = "Недавние сайты";
        const rec = recent();
        el.innerHTML = rec.length ? rec.map(r => `<button class="sp-board" data-u="${VG.esc(r.url)}"><b>${VG.esc(r.title)}</b><small>${VG.esc(r.url.replace(/^https?:\/\//, "").slice(0, 60))}</small></button>`).join("")
          : `<p class="sp-hist">Здесь будут сайты, которые ты открывал</p>`;
        el.querySelectorAll("[data-u]").forEach(b => b.onclick = () => { VG.openDrawer(false); if (cur?.name === "web") go(cur, b.dataset.u); });
      },
    };
  }
  document.addEventListener("keydown", (e) => {          // ⌘T / ⌘W while the browser is on screen (and focus is VG's)
    if (!cur || cur.name !== "web" || !(e.metaKey || e.ctrlKey)) return;
    if (e.key === "t" || e.key === "е") { e.preventDefault(); newTab(); }
    else if (e.key === "w" || e.key === "ц") { e.preventDefault(); closeTab(T.active); }
  });

  /* ---------- the SP split: the board on the left, a pane on the right; drag the divider ---------- */
  let splitF = null;
  const view = () => document.getElementById("view-sp");
  function applyW() {
    const w = Math.min(75, Math.max(25, parseFloat(localStorage.getItem("vg.splitW")) || 50));
    view().style.setProperty("--sw", w + "%");
  }
  VG.panes = {
    splitName: () => (["tg", "web"].includes(localStorage.getItem("vg.split")) ? localStorage.getItem("vg.split") : "tg"),
    isSplit: () => localStorage.getItem("vg.splitOn") === "1",
    splitOpen(name) {
      if (name) localStorage.setItem("vg.split", name);
      localStorage.setItem("vg.splitOn", "1");
      this.onSp(true);
    },
    splitClose() {
      localStorage.setItem("vg.splitOn", "0");
      if (VG.mode === "sp") close();
      this.onSp(VG.mode === "sp");
    },
    onSp(visible) {                            // sp.js calls this from SP's onShow / onHide
      const on = this.isSplit();
      view().classList.toggle("split", on);
      document.getElementById("sp-split").classList.toggle("hidden", !on);
      applyW();
      if (!visible || !on) { if (splitF && cur === splitF) close(); return; }
      if (!splitF) splitF = frame(document.getElementById("sp-pv"), { name: this.splitName(), split: true });
      splitF.name = this.splitName();
      open(splitF, VG.mode === "sp" ? 650 : 0);
    },
  };
  // the divider
  const divider = (div, box, key, apply) => div.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    div.setPointerCapture(e.pointerId);
    document.body.classList.add("sp-resizing");
    const b = box().getBoundingClientRect();
    const mv = (ev) => {
      const w = Math.min(75, Math.max(25, (b.right - ev.clientX) / b.width * 100));
      localStorage.setItem(key, w.toFixed(1));
      apply();
    };
    const up = () => { div.removeEventListener("pointermove", mv); div.removeEventListener("pointerup", up); document.body.classList.remove("sp-resizing"); };
    div.addEventListener("pointermove", mv);
    div.addEventListener("pointerup", up);
  });
  divider(document.getElementById("sp-div"), view, "vg.splitW", applyW);

  /* ---------- the browser beside a chat (Dima, 2026-12-25): the person and Claude work in the same tabs ----------
     Claude's side is app/web_hands.py: it asks this page for tabs and tells it when to show the panel. */
  const ccView = () => document.getElementById("view-cc"), ccBox = document.getElementById("cc-web");
  let ccF = null, ccOn = false, asking = null, atWork = "";
  const want = {};                             // chat -> 1 = Claude opened the browser there, 0 = the person closed it
  const ccW = () => ccView().style.setProperty("--cw", Math.min(75, Math.max(25, parseFloat(localStorage.getItem("vg.ccW")) || 54)) + "%");
  divider(document.getElementById("cc-webdiv"), ccView, "vg.ccW", ccW);
  function askPaint() {
    document.querySelectorAll(".pv-ask").forEach(b => { b.classList.toggle("hidden", !asking); if (asking) b.querySelector("span").textContent = asking.text; });
    if (ccF) ccF.el.querySelector(".pv-cl").classList.toggle("hidden", !atWork || !!asking);
    ccF?.el.classList.toggle("claude", !!atWork);
  }
  const chatNow = () => VG.modes.cc?.current?.() || "";
  Object.assign(VG.panes, {
    ccOpen() {
      if (!api()?.pane_show) { VG.toast("Браузер работает в приложении VG на Mac"); return; }
      ccOn = true;
      if (!ccF) ccF = frame(document.getElementById("cc-pv"), { name: "web", split: true, cc: true });
      ccBox.classList.remove("hidden"); ccView().classList.add("web-on"); ccW();
      document.getElementById("cc-globe")?.classList.add("on");
      if (VG.mode === "cc" && cur !== ccF) open(ccF, 0);
    },
    ccClose(byHand) {
      ccOn = false;
      if (byHand && chatNow()) want[chatNow()] = 0;
      if (cur && cur === ccF) close();
      ccBox.classList.add("hidden"); ccView().classList.remove("web-on");
      document.getElementById("cc-globe")?.classList.remove("on");
    },
    ccToggle() { if (ccOn) this.ccClose(true); else { if (chatNow()) want[chatNow()] = 1; this.ccOpen(); } },
    onCc(visible) { if (!visible) { if (cur && cur === ccF) close(); } else if (ccOn) open(ccF, 650); else if (want[chatNow()]) this.ccOpen(); },
    ccChat(id) {                               // another chat is on screen: its browser comes, another chat's one goes
      if (id && want[id]) this.ccOpen();
      else if (ccOn && Object.entries(want).some(([k, v]) => v && k !== id)) this.ccClose(false);
    },
    claude: {
      list: () => T.list.map(t => ({ name: "web:" + t.id, url: t.url, title: t.title, on: !!cur && cur.name === "web" && t.id === T.active })),
      tab(name) {
        const t = T.list.find(x => "web:" + x.id === name) || T.cur();
        if (t.url) created.add("web:" + t.id);
        return { name: "web:" + t.id, url: t.url, title: t.title };
      },
      open({ url, tab, fresh, chat }) {
        let t = fresh ? null : T.list.find(x => "web:" + x.id === tab);
        if (!t && !T.cur().url) t = T.cur();
        if (!t) { t = { id: "t" + Date.now().toString(36), url: "", title: "" }; T.list.push(t); }
        t.url = url; t.title = url.replace(/^https?:\/\/(www\.)?/, "").split("/")[0]; T.save();
        created.add("web:" + t.id);
        return { name: "web:" + t.id };
      },
      show(name, chat, force) {
        atWork = chat;
        const id = name.slice(4), here = VG.mode === "cc" && (!chatNow() || chatNow() === chat);
        if (force || want[chat] === undefined) want[chat] = 1;
        if (!want[chat]) return askPaint();     // the person closed the panel: Claude goes on without it
        if (here || !cur || cur.name !== "web") { if (T.active !== id && T.list.some(t => t.id === id)) { T.active = id; T.save(); if (cur?.name === "web") paint(cur); } }
        if (here) this_.ccOpen(); else if (force) VG.toast("Claude открыл браузер в своём чате");
        askPaint();
      },
      ask(a) { asking = a; this.show(a.tab, a.chat, true); askPaint(); },
      asked(id) { if (asking?.id === id) { asking = null; askPaint(); } },
      done(chat) { if (atWork === chat) atWork = ""; if (asking?.chat === chat) asking = null; askPaint(); },
    },
  });
  const this_ = VG.panes;
  document.getElementById("cc-globe").onclick = () => VG.panes.ccToggle();
  document.addEventListener("visibilitychange", () => { if (cur && !raf) raf = requestAnimationFrame(tick); });
})();
