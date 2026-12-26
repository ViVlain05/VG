/* SP — the board (Dima, 2026-12-21). The tldraw bundle (~2 MB, app/static/board/board.js, sources in board/) loads
   only the first time SP opens. Finder drops land on the board as links to the originals. */
(() => {
  let mod = null, loading = null;
  const root = () => document.getElementById("sp-root");
  /* VG's interface scale is CSS zoom on <html>. Any zoom above the board breaks tldraw in WebKit (the mouse lands
     «сбоку», text outlines stretch into triangles, shapes «магнитятся»). While SP is open the zoom moves off <html>
     onto VG's own chrome (top bar, drawer, dialogs — vg.css html.sp-z); the board itself runs unzoomed. */
  let spOn = false, held = 0;
  function zoomFix() {
    const h = document.documentElement, was = h.classList.contains("sp-z") + ":" + held;
    if (spOn) {
      const z = parseFloat(h.style.zoom || "") || 0;
      if (z) { held = z; h.style.zoom = ""; }
      const on = held && held !== 1;
      h.classList.toggle("sp-z", !!on);
      if (on && h.style.getPropertyValue("--vgz") !== String(held)) h.style.setProperty("--vgz", String(held));
    } else if (held) {
      const z = held; held = 0;
      h.classList.remove("sp-z");
      h.style.removeProperty("--vgz");
      h.style.zoom = z === 1 ? "" : String(z);
    }
    if (was !== h.classList.contains("sp-z") + ":" + held)               // the modes pill re-measures
      requestAnimationFrame(() => window.dispatchEvent(new Event("resize")));
  }
  new MutationObserver(zoomFix).observe(document.documentElement, { attributes: true, attributeFilter: ["style"] });
  /* The board's theme before the board itself is here (2026-12-26: a dark board flashed white while it loaded). The colours are
     those of board/src/theme.js; tldraw keeps its scheme in its own key, which VG's window wipes on every start. */
  const PAPER = { light: "#f2f2f2", dark: "#161618", black: "#0a0a0a" };
  function paper() {
    const t = localStorage.getItem("vg.board.theme") || (localStorage.getItem("vg.board.dark") === "1" ? "dark" : "light");
    root().style.setProperty("--sp-bg", PAPER[t] || PAPER.light);
    const K = "TLDRAW_USER_DATA_v3";
    if (!mod && !localStorage.getItem(K)) localStorage.setItem(K, JSON.stringify({ version: 14,
      user: { id: "vg-" + Math.random().toString(36).slice(2), locale: "ru", colorScheme: t === "light" ? "light" : "dark", isWrapMode: true } }));
  }
  function load() {
    if (mod || loading) return loading;
    if (!document.getElementById("sp-css")) {
      const l = document.createElement("link");
      l.id = "sp-css"; l.rel = "stylesheet"; l.href = "/static/board/board.css?v=" + Date.now();
      document.head.appendChild(l);
    }
    loading = import("/static/board/board.js?v=" + Date.now())
      .then(m => { mod = m.mount(root()); setTimeout(() => mod.onShow(), 60); return mod; })
      .catch(e => { root().innerHTML = '<div class="sp-err">Доска не загрузилась: ' + VG.esc(e.message || e) + "</div>"; loading = null; });
    return loading;
  }
  const head = (sp) => {                       // VG's ☰ drawer: «Доски» here, «История» elsewhere
    const h = document.querySelector("#drawer .dhead h2"), c = document.getElementById("clearHist");
    if (h) h.textContent = sp ? "Доски" : "История";
    if (c) c.classList.toggle("hidden", sp);
  };
  VG.modes.sp = {
    onShow() { spOn = true; paper(); zoomFix(); if (mod) mod.onShow(); else load(); VG.panes?.onSp(true); },
    onHide() { spOn = false; zoomFix(); mod?.onHide(); head(false); VG.panes?.onSp(false); },
    onDrop(paths) {
      if (mod) mod.addPaths(paths);
      else load()?.then(m => m && setTimeout(() => m.addPaths(paths), 400));
    },
    onDrawer() { head(true); },
    async renderHistory(el) {
      head(true);
      let r; try { r = await VG.api("/api/board/list"); } catch { return; }
      const cur = mod?.current?.();
      el.innerHTML = `<button class="sp-new">+ Новая доска</button>` + (r.boards || []).map(b =>
        `<button class="sp-board${b.id === cur ? " on" : ""}" data-id="${b.id}"><b>${VG.esc(b.name)}</b><small>${VG.fmtWhen(b.updated)}</small></button>`).join("")
        + `<p class="sp-hist">Папка: Документы → VG → Space</p>`;
      el.querySelector(".sp-new").onclick = async () => { await (mod || await load())?.newBoard(); VG.openDrawer(false); };
      el.querySelectorAll(".sp-board").forEach(b => b.onclick = async () => { (mod || await load())?.openBoard(b.dataset.id); VG.openDrawer(false); });
    },
  };
})();
