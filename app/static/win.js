/* Windows (2026-12-06): every Mac shortcut works with Ctrl. The rest of VG checks e.metaKey (⌘); here, before any other
   script listens, a Ctrl press is shown to them as ⌘ too. And «⌘» in hints and tooltips reads «Ctrl+». */
(() => {
  if (!/Windows/i.test(navigator.userAgent)) return;
  document.documentElement.classList.add("win");
  const asMeta = (e) => {
    if (e.ctrlKey && !e.metaKey) {
      try { Object.defineProperty(e, "metaKey", { get: () => true }); } catch { /* sealed */ }
    }
  };
  for (const t of ["keydown", "keyup", "keypress", "mousedown", "mouseup", "click", "dblclick", "wheel", "pointerdown", "contextmenu"])
    window.addEventListener(t, asMeta, true);
  const fix = (s) => s.replace(/⌘\s?/g, "Ctrl+").replace(/в Finder/g, "в Проводнике").replace(/Finder/g, "Проводник");
  const has = (s) => s.includes("⌘") || s.includes("Finder");
  // the home-PC render lane is Mac-side only (on Windows this PC is the GPU)
  const css = document.createElement("style");
  css.textContent = "html.win #vs-pcRow,html.win #set-imgapi{display:none!important}";   // + the Mac→VM image API
  document.head.appendChild(css);
  const walk = (root) => {
    if (root.nodeType === 3) { if (has(root.nodeValue)) root.nodeValue = fix(root.nodeValue); return; }
    if (root.nodeType !== 1) return;
    if (root.title && has(root.title)) root.title = fix(root.title);
    const ph = root.getAttribute && root.getAttribute("placeholder");
    if (ph && has(ph)) root.setAttribute("placeholder", fix(ph));
    for (const c of root.childNodes) walk(c);
  };
  const start = () => {
    walk(document.body);
    new MutationObserver((ms) => ms.forEach((m) => {
      if (m.type === "attributes") walk(m.target);
      else if (m.type === "characterData") walk(m.target);
      else m.addedNodes.forEach(walk);
    })).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["title", "placeholder"] });
  };
  document.readyState === "loading" ? document.addEventListener("DOMContentLoaded", start) : start();
})();
