/* Document reader (Dima, 2026-12-21): PDF / Word / text / slides inside VG — a calm dark room, the pages on it.
   PDF pages come as crisp pictures (PDFKit, /api/board/pdfpage), Word / RTF / text as one clean paper page,
   slides and sheets as a big Quick Look picture. Esc closes, ⌘+ / ⌘− or the buttons zoom, the counter follows the scroll. */
(() => {
  const SV = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
  const I = {
    minus: SV('<path d="M6 12h12"/>'), plus: SV('<path d="M12 6v12M6 12h12"/>'), close: SV('<path d="M6 6l12 12M18 6L6 18"/>'),
    open: SV('<path d="M14 4.5h5.5V10"/><path d="M19.5 4.5 11 13"/><path d="M17 13.5V19a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1h5.5"/>'),
    folder: SV('<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'),
    fit: SV('<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>'),
  };
  const PAPER_CSS = `:host{all:initial} .doc{font:16px/1.65 "TT Commons",-apple-system,BlinkMacSystemFont,sans-serif;color:#1d1d1f}
    .doc *{font-family:inherit !important;color:inherit;max-width:100%} .doc p{margin:0 0 .8em;font-size:16px !important;line-height:1.65 !important}
    .doc h1,.doc h2,.doc h3{line-height:1.25;margin:1.2em 0 .5em} .doc table{border-collapse:collapse;font-size:14px}
    .doc td,.doc th{border:1px solid #e3e3e6;padding:6px 10px} .doc img{height:auto;border-radius:6px} .doc pre{white-space:pre-wrap}
    .doc ul,.doc ol{padding-left:1.4em} .doc li{margin:.25em 0}`;
  let el = null, st = null;

  const post = (url, body) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).catch(() => {});
  const q = (o) => `b=${encodeURIComponent(o.b)}&p=${encodeURIComponent(o.path)}`;

  function close() {
    if (!el) return;
    el.classList.remove("open");
    const e = el; el = null; st = null;
    setTimeout(() => e.remove(), 220);
    document.removeEventListener("keydown", onKey, true);
  }
  function onKey(e) {
    if (!el) return;
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
    else if ((e.metaKey || e.ctrlKey) && (e.key === "=" || e.key === "+")) { e.preventDefault(); e.stopPropagation(); zoom(st.z + 0.15); }
    else if ((e.metaKey || e.ctrlKey) && e.key === "-") { e.preventDefault(); e.stopPropagation(); zoom(st.z - 0.15); }
  }
  function zoom(z) {
    if (!st) return;
    const sc = el.querySelector(".dv-scroll"), mid = (sc.scrollTop + sc.clientHeight / 2) / Math.max(1, sc.scrollHeight);
    st.z = Math.max(0.4, Math.min(3, Math.round(z * 100) / 100));
    el.style.setProperty("--dvw", Math.round(st.base * st.z) + "px");
    el.querySelector(".dv-z").textContent = Math.round(st.z * 100) + "%";
    if (st.kind === "pdf") el.querySelectorAll(".dv-page img").forEach(img => {          // sharper pictures when zoomed in
      const want = st.base * st.z * devicePixelRatio > 1500 ? 2400 : 1400;
      if (img.dataset.w !== String(want)) { img.dataset.w = want; img.src = img.dataset.src + "&w=" + want; }
    });
    requestAnimationFrame(() => { sc.scrollTop = mid * sc.scrollHeight - sc.clientHeight / 2; });
  }
  function counter() {
    if (!st || st.kind !== "pdf") return;
    const sc = el.querySelector(".dv-scroll"), mid = sc.getBoundingClientRect().top + sc.clientHeight / 2;
    let n = 1;
    el.querySelectorAll(".dv-page").forEach((p, i) => { if (p.getBoundingClientRect().top < mid) n = i + 1; });
    el.querySelector(".dv-n").textContent = `${n} / ${st.pages}`;
  }

  async function open(o) {                    // o: {b: board id, path, name}
    close();
    el = document.createElement("div");
    el.className = "dv";
    const ext = (o.name.split(".").pop() || "").toUpperCase();
    el.innerHTML = `
      <div class="dv-top">
        <div class="dv-name"><i>${VG.esc(ext)}</i><span title="${VG.esc(o.path)}">${VG.esc(o.name)}</span></div>
        <div class="dv-mid"><span class="dv-n"></span></div>
        <div class="dv-act">
          <button data-a="out" title="Меньше  ⌘−">${I.minus}</button><span class="dv-z">100%</span><button data-a="in" title="Больше  ⌘+">${I.plus}</button>
          <button data-a="fit" title="По ширине">${I.fit}</button><i class="dv-sep"></i>
          <button data-a="app" title="Открыть в приложении (редактировать)">${I.open}</button>
          <button data-a="finder" title="Показать в Finder">${I.folder}</button>
          <button data-a="close" title="Закрыть  Esc">${I.close}</button>
        </div>
      </div>
      <div class="dv-scroll"><div class="dv-pages"><div class="dv-wait">Открываю…</div></div></div>`;
    document.body.appendChild(el);
    requestAnimationFrame(() => el?.classList.add("open"));
    document.addEventListener("keydown", onKey, true);
    const me = el;
    el.addEventListener("pointerdown", (e) => { if (e.target.classList.contains("dv-scroll") || e.target.classList.contains("dv-pages")) close(); });
    el.querySelectorAll(".dv-act button").forEach(b => b.onclick = () => {
      const a = b.dataset.a;
      if (a === "close") close();
      else if (a === "in") zoom(st.z + 0.15);
      else if (a === "out") zoom(st.z - 0.15);
      else if (a === "fit") zoom((el.querySelector(".dv-scroll").clientWidth - 80) / st.base);
      else if (a === "app") post("/api/board/open-file", { path: o.path });
      else if (a === "finder") post("/api/board/reveal-file", { path: o.path });
    });
    el.querySelector(".dv-scroll").addEventListener("scroll", () => requestAnimationFrame(counter), { passive: true });

    let info = { kind: "image" };
    try { info = await (await fetch(`/api/board/doc?${q(o)}`)).json(); } catch {}
    if (el !== me) return;
    const box = el.querySelector(".dv-pages");
    const avail = el.querySelector(".dv-scroll").clientWidth - 80;
    if (info.kind === "pdf" && info.pages?.length) {
      const maxW = Math.max(...info.pages.map(p => p[0]));
      st = { kind: "pdf", z: 1, pages: info.pages.length, base: Math.min(900, avail, maxW >= info.pages[0][1] ? 1100 : 900) };
      box.innerHTML = info.pages.map((p, i) => `<div class="dv-page" style="aspect-ratio:${p[0]}/${p[1]}"><img loading="lazy" decoding="async" alt="" data-src="/api/board/pdfpage?${q(o)}&n=${i}" data-w="1400" src="/api/board/pdfpage?${q(o)}&n=${i}&w=1400"></div>`).join("");
      el.classList.add("is-pdf");
    } else if (info.kind === "html") {
      st = { kind: "html", z: 1, base: Math.min(820, avail) };
      box.innerHTML = `<div class="dv-paper"></div>`;
      const host = box.querySelector(".dv-paper").attachShadow({ mode: "open" });
      let html = "";
      try { html = await (await fetch(`/api/board/preview?${q(o)}`)).text(); } catch {}
      const body = (html.match(/<body[^>]*>([\s\S]*)<\/body>/i) || [, html])[1].replace(/<style[\s\S]*?<\/style>/gi, "");
      host.innerHTML = `<style>${PAPER_CSS}</style><div class="doc">${body || "Не получилось открыть"}</div>`;
    } else {
      st = { kind: "image", z: 1, base: Math.min(1100, avail) };
      box.innerHTML = `<div class="dv-page dv-pic"><img alt="" src="/api/board/${encodeURIComponent(o.b)}/big?p=${encodeURIComponent(o.path)}"></div>`;
    }
    el.style.setProperty("--dvw", st.base + "px");
    el.querySelector(".dv-z").textContent = "100%";
    counter();
  }
  VG.docview = { open, close };
})();
