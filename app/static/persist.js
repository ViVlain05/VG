/* Keep the page's own settings across restarts (Dima, 2026-12-21: the board went back to white after an update).
   VG's window wipes localStorage on every start (pywebview private mode) and the page's address changes, so the
   keys VG uses (vg.*, tr.*, cc.*) are mirrored to ~/Library/Application Support/VG/ui_state.json: read back here
   before anything else runs, written behind every change. */
(() => {
  const KEEP = /^(vg\.|tr\.|cc\.)/;
  try {
    const x = new XMLHttpRequest();
    x.open("GET", "/api/ui-state", false);           // synchronous on purpose: the other scripts read localStorage at load
    x.send();
    if (x.status === 200) {
      const saved = JSON.parse(x.responseText || "{}");
      for (const [k, v] of Object.entries(saved)) if (KEEP.test(k) && typeof v === "string") localStorage.setItem(k, v);
    }
  } catch {}
  let pend = {}, t = 0;
  const flush = (beacon) => {
    clearTimeout(t); t = 0;
    if (!Object.keys(pend).length) return;
    const body = JSON.stringify(pend); pend = {};
    if (beacon && navigator.sendBeacon) navigator.sendBeacon("/api/ui-state", new Blob([body], { type: "application/json" }));
    else fetch("/api/ui-state", { method: "POST", headers: { "Content-Type": "application/json" }, body, keepalive: true }).catch(() => {});
  };
  const queue = (k, v) => { pend[k] = v; clearTimeout(t); t = setTimeout(flush, 400); };
  const set = Storage.prototype.setItem, del = Storage.prototype.removeItem;
  Storage.prototype.setItem = function (k, v) {
    set.call(this, k, v);
    if (this === window.localStorage && KEEP.test(String(k))) queue(String(k), String(v));
  };
  Storage.prototype.removeItem = function (k) {
    del.call(this, k);
    if (this === window.localStorage && KEEP.test(String(k))) queue(String(k), null);
  };
  addEventListener("pagehide", () => flush(true));
  addEventListener("beforeunload", () => flush(true));
})();
