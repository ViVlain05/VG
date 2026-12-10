/* TR — translator RU ↔ EN (2026-12-09). Starts as one field like VD / VE; Enter -> the field melts away and two panes
   (source | translation) come in. «Быстро» = system OCR + Google, «Подробно» = the local Qwen 4B. Text or a picture (Cmd/Ctrl+V, drop, pick). */
(() => {
const $ = (id) => document.getElementById(id);
const esc = (s) => VG.esc(s);
const IMG_RE = /\.(png|jpe?g|webp|gif|heic|bmp|tiff?)$/i;
let dir = "auto", qual = "fast", img = null, job = null, timer = null, last = "", split = false, ov = null, showOrig = false;
try { dir = localStorage.getItem("tr.dir") || "auto"; qual = localStorage.getItem("tr.q") || "fast"; } catch {}

const src = () => (split ? $("tr-text") : $("tr-q"));
function setDir(d) {
  dir = d; try { localStorage.setItem("tr.dir", d); } catch {}
  document.querySelectorAll("#tr-dir button").forEach(b => b.classList.toggle("on", b.dataset.d === d));
}
function setQual(q, rerun) {
  qual = q === "full" ? "full" : "fast"; try { localStorage.setItem("tr.q", qual); } catch {}
  document.querySelectorAll("#tr-ql button").forEach(b => b.classList.toggle("on", b.dataset.q === qual));
  if (rerun && split && !job && (src().value.trim() || img)) go();   // switched while working: translate again
}
/* the picture with the translation painted over each text block (like Google / Yandex photo translation) */
function bgOf(d, W, x0, y0, x1, y1) {
  const rs = [], gs = [], bs = [];
  const put = (x, y) => { if (x < 0 || y < 0 || x >= W || y >= d.height) return; const i = (y * W + x) * 4; rs.push(d.data[i]); gs.push(d.data[i + 1]); bs.push(d.data[i + 2]); };
  const step = Math.max(1, Math.round((x1 - x0) / 40));
  for (let x = x0; x <= x1; x += step) { put(x, y0); put(x, y1); }
  for (let y = y0; y <= y1; y += Math.max(1, Math.round((y1 - y0) / 12))) { put(x0, y); put(x1, y); }
  const med = (a) => { a.sort((p, q) => p - q); return a[a.length >> 1] || 0; };
  return [med(rs), med(gs), med(bs)];
}
function inkOf(d, W, x0, y0, x1, y1, bg) {
  let n = 0, r = 0, g = 0, b = 0;
  const sx = Math.max(1, Math.round((x1 - x0) / 60)), sy = Math.max(1, Math.round((y1 - y0) / 20));
  for (let y = y0; y < y1; y += sy) for (let x = x0; x < x1; x += sx) {
    const i = (y * W + x) * 4, dr = d.data[i] - bg[0], dg = d.data[i + 1] - bg[1], db = d.data[i + 2] - bg[2];
    if (dr * dr + dg * dg + db * db > 9000) { n++; r += d.data[i]; g += d.data[i + 1]; b += d.data[i + 2]; }
  }
  if (n > 3) return [r / n, g / n, b / n];
  return (bg[0] * .3 + bg[1] * .59 + bg[2] * .11) > 140 ? [17, 17, 17] : [245, 245, 245];
}
function wrapLines(ctx, text, maxW) {
  const out = []; let cur = "";
  for (const w of text.split(/\s+/)) {
    const t = cur ? cur + " " + w : w;
    if (ctx.measureText(t).width <= maxW || !cur) cur = t; else { out.push(cur); cur = w; }
  }
  if (cur) out.push(cur);
  return out;
}
/* both pictures as big as their pane allows (Dima, 2026-12-09: «картинки маленькие, вокруг много места») */
function fitBox(box, W, H, k) {
  if (!(k > 0)) return;
  box.style.width = Math.floor(W * k) + "px"; box.style.height = Math.floor(H * k) + "px";
  box.style.setProperty("--k", k);
}
function fitAll() {
  const im = $("tr-imgEl"), cv = $("tr-cv"), panes = $("tr-panes"), view = $("view-tr");
  const items = [];
  if (img && im.naturalWidth) items.push([$("tr-img"), $("tr-imgBox"), im.naturalWidth, im.naturalHeight]);
  if (ov && cv.width) items.push([$("tr-ov"), $("tr-ovBox"), cv.width, cv.height]);
  if (!split || !img || !items.length) { panes.style.height = ""; return; }
  // the panes are as tall as the picture needs, never taller than the window (a wide picture -> short panes)
  const zr = (view.getBoundingClientRect().height / view.offsetHeight) || 1;
  const avail = view.clientHeight - (panes.getBoundingClientRect().top - view.getBoundingClientRect().top) / zr - 20;
  // the opened text under the translation makes the pane longer (the page scrolls), the pictures stay the same size
  const open = $("tr-outPane").classList.contains("open"), res = $("tr-res");
  const extra = open && ov ? res.offsetHeight + parseFloat(getComputedStyle(res).marginTop) : 0;
  const m = items.map(([area, , W, H]) => {
    const cs = getComputedStyle(area), pane = area.parentElement, isOut = area.id === "tr-ov";
    const padV = parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom);
    const base = pane.clientHeight - area.clientHeight + padV - (isOut ? extra : 0);
    const aw = area.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    return { W, H, base: base + (isOut ? extra : 0), k: Math.min(aw / W, (avail - base) / H, 2.5) };
  });
  const k = Math.min(...m.map(x => x.k));                // one scale: the two pictures are always the same size
  const need = Math.max(...m.map(x => x.H * k + x.base));
  panes.style.height = Math.round(Math.max(340, extra ? need : Math.min(avail, need))) + "px";
  items.forEach(([, box, W, H]) => fitBox(box, W, H, k));
}
/* an invisible text layer over the canvas: the words on the picture select and copy like normal text */
function textLayer(lay, W, H) {
  $("tr-tl").innerHTML = lay.map(L => L.lines.map((l, i) =>
    `<div style="left:${(L.x / W * 100).toFixed(3)}%;top:${((L.top + i * L.lh - L.lh / 2) / H * 100).toFixed(3)}%;` +
    `font-size:calc(var(--k) * ${L.fs.toFixed(2)}px);line-height:calc(var(--k) * ${L.lh.toFixed(2)}px)">${esc(l)}${i < L.lines.length - 1 ? " " : "\n"}</div>`
  ).join("")).join("");
}
async function paint() {
  const cv = $("tr-cv"); if (!ov || !img) return;
  const im = new Image(); im.src = "/cc/api/media?path=" + encodeURIComponent(img);
  await im.decode().catch(() => {});
  const W = im.naturalWidth, H = im.naturalHeight; if (!W) return;
  cv.width = W; cv.height = H; fitAll();
  const ctx = cv.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(im, 0, 0);
  const d = ctx.getImageData(0, 0, W, H);
  const font = `-apple-system, "SF Pro Text", "Segoe UI", Arial, sans-serif`;
  const lay = [];
  for (const b of ov.blocks || []) {
    if (!(b.out || "").trim()) continue;
    if (showOrig) {                               // the original on screen: its words go into the text layer
      const pad = Math.max(2, b.lh * H * 0.18), fs = Math.max(8, b.lh * H * 0.86);
      ctx.font = `600 ${fs}px ${font}`;
      const lines = (b.src || "").split("\n").flatMap(s => wrapLines(ctx, s.trim(), b.w * W + pad)).filter(Boolean);
      const lh = lines.length > 1 ? (b.h * H - fs) / (lines.length - 1) : fs * 1.18;
      lay.push({ x: b.x * W, top: b.y * H + fs / 2, lh: Math.max(fs, lh), fs, lines });
      continue;
    }
    const pad = Math.max(2, b.lh * H * 0.18);
    const x0 = Math.max(0, Math.floor(b.x * W - pad)), y0 = Math.max(0, Math.floor(b.y * H - pad));
    const x1 = Math.min(W - 1, Math.ceil((b.x + b.w) * W + pad)), y1 = Math.min(H - 1, Math.ceil((b.y + b.h) * H + pad));
    const bg = bgOf(d, W, x0, y0, x1, y1), ink = inkOf(d, W, x0 + 1, y0 + 1, x1 - 1, y1 - 1, bg);
    const fs0 = Math.max(8, b.lh * H * 0.86), boxH = y1 - y0 - pad;
    const fit = (boxW) => {
      let fs = fs0, lines = [];
      for (let k = 0; k < 30; k++) {
        ctx.font = `600 ${fs}px ${font}`;
        lines = wrapLines(ctx, b.out.trim(), boxW);
        const widest = Math.max(...lines.map(l => ctx.measureText(l).width));
        if ((lines.length * fs * 1.18 <= boxH * 1.08 && widest <= boxW * 1.02) || fs <= 8) break;
        fs *= 0.92;
      }
      return { fs, lines };
    };
    let xe = x1, f = fit(x1 - x0 - pad);
    if (f.fs < fs0 * 0.72) {                    // a longer translation: let the block grow right (a flat background only)
      const wide = Math.min(W - 1 - Math.round(pad), Math.round(x0 + (x1 - x0) * 1.7));
      const g = fit(wide - x0 - pad);
      if (g.fs > f.fs * 1.15) {
        const ext = bgOf(d, W, x1, y0, wide, y1), dist = Math.hypot(ext[0] - bg[0], ext[1] - bg[1], ext[2] - bg[2]);
        if (dist < 40) { xe = wide; f = g; }
      }
    }
    ctx.fillStyle = `rgb(${bg.map(Math.round).join(",")})`;
    ctx.fillRect(x0, y0, xe - x0, y1 - y0);
    let fs = f.fs, lines = f.lines;
    ctx.font = `600 ${fs}px ${font}`;
    ctx.fillStyle = `rgb(${ink.map(Math.round).join(",")})`; ctx.textBaseline = "middle";
    const lh = fs * 1.18, top = y0 + (y1 - y0 - lines.length * lh) / 2 + lh / 2;
    lines.forEach((l, i) => ctx.fillText(l, x0 + pad / 2, top + i * lh));
    lay.push({ x: x0 + pad / 2, top, lh, fs, lines });
  }
  textLayer(lay, W, H);
}
function setOrig(on) {
  showOrig = !!on; $("tr-orig").classList.toggle("on", showOrig);
  $("tr-orig").textContent = showOrig ? "Перевод" : "Оригинал";
  paint();
}
function setMore(on) {
  $("tr-outPane").classList.toggle("open", !!on); $("tr-more").classList.toggle("on", !!on);
  requestAnimationFrame(fitAll);
}
function showOverlay(o) {
  ov = o && o.blocks && o.blocks.length ? o : null; showOrig = false;
  $("tr-ov").classList.toggle("hidden", !ov); $("tr-outPane").classList.toggle("has-ov", !!ov);
  for (const id of ["tr-save", "tr-orig", "tr-more"]) $(id).classList.toggle("hidden", !ov);
  $("tr-orig").classList.remove("on"); $("tr-orig").textContent = "Оригинал";
  setMore(false);
  if (ov) paint(); else $("tr-tl").innerHTML = "";
}
function grow() {
  const t = $("tr-q"); t.style.height = "44px"; t.style.height = Math.min(190, t.scrollHeight) + "px"; t.classList.toggle("scroll", t.scrollHeight > 192);
  $("tr-form").classList.toggle("has-text", !!(t.value.trim() || img));
}
function count() { const n = $("tr-text").value.trim().length; $("tr-n").textContent = n ? `${n} симв.` : ""; }
function setImg(p) {
  img = p || null;
  const url = img ? "/cc/api/media?path=" + encodeURIComponent(img) : "";
  $("tr-qimg").classList.toggle("hidden", !img); if (img) $("tr-qimgEl").src = url;
  $("tr-img").classList.toggle("hidden", !img); if (img) $("tr-imgEl").src = url;
  $("tr-srcPane").classList.toggle("with-img", !!img); $("tr-wrap").classList.toggle("has-img", !!img);
  if (img) requestAnimationFrame(fitAll);
  grow();
}
function out(html, cls) { const r = $("tr-res"); r.className = "tr-res" + (cls ? " " + cls : ""); r.innerHTML = html; }
function busy(on, why) {
  $("tr-go").disabled = on; $("tr-send").classList.toggle("loading", on);
  $("tr-state").innerHTML = on ? `<i class="tr-spin"></i>${esc(why || "перевожу…")}` : "";
}

/* start -> split: the field blurs out, the panes come in */
function toSplit() {
  if (split) return Promise.resolve();
  split = true;
  $("tr-text").value = $("tr-q").value; count();
  $("tr-start").classList.add("leave");
  return new Promise(res => setTimeout(() => {
    $("tr-wrap").classList.add("split"); $("tr-start").classList.remove("leave"); res();
  }, 240));
}
function toStart() {
  if (job) { clearInterval(timer); job = null; busy(false); }
  split = false; last = "";
  $("tr-wrap").classList.remove("split");
  $("tr-q").value = ""; $("tr-text").value = ""; setImg(null); out(""); showOverlay(null);
  setTimeout(() => $("tr-q").focus(), 30);
}

async function go() {
  const text = src().value.trim();
  if (!text && !img) { src().focus(); return; }
  if (job) return;
  busy(true, img && !text ? "читаю картинку…" : "перевожу…");
  await toSplit();
  showOverlay(null);
  out(`<i class="tr-sk"></i><i class="tr-sk"></i><i class="tr-sk"></i>`, "wait");
  let r;
  try { r = await VG.api("/tr/api/translate", { text, images: img ? [img] : [], dir, quality: qual }); } catch (e) { r = { ok: false, error: String(e) }; }
  if (!r.ok) { busy(false); out(esc(r.error || "Не получилось"), "err"); return; }
  if (r.state === "done") { busy(false); finish(r); return; }
  job = r.id;
  if (r.dir === "ru-en" || r.dir === "en-ru") busy(true, (r.dir === "ru-en" ? "RU → EN" : "EN → RU") + " · перевожу…");
  clearInterval(timer); timer = setInterval(poll, 600);
}
async function poll() {
  if (!job) return;
  const id = job;
  let r; try { r = await VG.api("/tr/api/result/" + id); } catch { return; }
  if (id !== job) return;
  if (r.state === "running") return;
  if (r.state === "waiting") { $("tr-state").innerHTML = `<i class="tr-spin"></i>${esc(r.why)}`; return; }
  clearInterval(timer); job = null; busy(false);
  if (r.state === "error") { out(esc(r.error || "Ошибка"), "err"); return; }
  finish(r);
}
function finish(r) {
  last = r.text || "";
  showOverlay(r.overlay);
  out(esc(last) || `<span class="tr-ph">Пустой ответ — попробуй ещё раз</span>`, "done");
  if (VG.drawerOpen && VG.drawerOpen()) VG.refreshHistory();
}
async function save() {
  if (!ov) return;
  const keep = showOrig; showOrig = false; await paint();
  const r = await VG.api("/tr/api/save", { data: $("tr-cv").toDataURL("image/png") }).catch(() => ({}));
  showOrig = keep; if (keep) paint();
  VG.toast(r.ok ? "Сохранено в «Загрузки»" : (r.error || "Не сохранилось"));
}
function copy() {
  if (!last) return;
  if (window.pywebview?.api?.copy) window.pywebview.api.copy(last); else navigator.clipboard?.writeText(last);
  VG.toast("Перевод скопирован");
}
async function addPaths(paths) {
  const p0 = (paths || []).find(x => IMG_RE.test(x));
  if (!p0) { VG.toast("Сюда — текст или картинка"); return; }
  let r = { ok: false };
  for (let i = 0; i < 8 && !r.ok; i++) {                 // a browser drag writes its file a moment after the drop
    if (i) await new Promise(res => setTimeout(res, 300));
    try { r = await VG.api("/tr/api/keep", { path: p0 }); } catch (e) { r = { ok: false, error: String(e) }; }
  }
  const wd = VG.lastWebDrop;
  if (!r.ok && wd && Date.now() - wd.t < 8000) {          // still nothing: take the picture from the drag data itself
    const got = await VG.imagesToPaths(wd.files, wd.urls);
    if (got.length) r = { ok: true, path: got[0] };
  }
  if (!r.ok) { VG.toast(r.error || "Картинка не найдена"); return; }
  setImg(r.path);
  if (split) go(); else $("tr-q").focus();               // on the start screen Enter sends it (Dima, 2026-12-09)
}
async function pick() {
  const w = window.pywebview?.api; if (!w) return;
  const p = w.pick_files ? await w.pick_files() : [await w.pick_file()];
  if (p && p.length) addPaths(p.filter(Boolean));
}
function renderHistory(el, items) {
  if (!items.length) { el.innerHTML = `<div class="empty">Переводов пока нет</div>`; return; }
  el.innerHTML = items.map(x => `<div class="hitem tr-h" data-id="${esc(x.id)}"><div class="tx">
    <span class="name">${esc((x.out || "").slice(0, 120))}</span>
    <span class="meta">${x.dir === "ru-en" ? "RU → EN" : x.dir === "en-ru" ? "EN → RU" : "перевод"} · ${x.image && !x.src ? "картинка" : esc((x.src || "").slice(0, 80))}</span>
  </div></div>`).join("");
  el.querySelectorAll(".tr-h").forEach(n => n.onclick = async () => {
    const x = items.find(i => i.id === n.dataset.id); if (!x) return;
    $("tr-q").value = x.src || ""; await toSplit();
    $("tr-text").value = x.src || ""; count(); setImg(x.image && !x.src ? x.image : null);
    last = x.out || ""; if (x.image && x.overlay) setImg(x.image); showOverlay(x.overlay); out(esc(last), "done"); VG.openDrawer(false);
  });
}

function init() {
  setDir(dir); setQual(qual);
  $("tr-ql").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b && b.dataset.q !== qual) setQual(b.dataset.q, true); });
  $("tr-orig").onclick = () => setOrig(!showOrig);
  $("tr-more").onclick = () => setMore(!$("tr-outPane").classList.contains("open"));
  $("tr-imgEl").addEventListener("load", fitAll);
  if (window.ResizeObserver) { const ro = new ResizeObserver(() => fitAll()); ro.observe($("tr-img")); ro.observe($("tr-ov")); }
  window.addEventListener("resize", () => requestAnimationFrame(fitAll));
  $("tr-save").onclick = save;
  $("tr-dir").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) setDir(b.dataset.d); });
  $("tr-form").addEventListener("submit", (e) => { e.preventDefault(); go(); });
  $("tr-go").onclick = go;
  $("tr-copy").onclick = copy;
  $("tr-new").onclick = toStart;
  $("tr-imgX").onclick = () => setImg(null);
  $("tr-qimgX").onclick = () => { setImg(null); $("tr-q").focus(); };
  $("tr-plus").onclick = pick;
  $("tr-pick").onclick = pick;
  for (const t of [$("tr-q"), $("tr-text")]) {
    t.addEventListener("input", () => (t.id === "tr-q" ? grow() : count()));
    t.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); go(); }
    });
    VG.bindImagePaste(t, addPaths);                      // a browser-style paste with a picture in it
  }
  // Cmd+V (Mac) / Ctrl+V (Windows — win.js shows it as ⌘): the app reads the clipboard itself — a copied picture,
  // a screenshot or Explorer / Finder files become the image; anything else is pasted as text.
  document.addEventListener("keydown", (e) => {
    if (VG.mode !== "tr") return;
    if (e.key === "Escape" && split && !job && !VG.drawerOpen?.()) { e.preventDefault(); toStart(); return; }
    if (!window.pywebview || !(e.metaKey && (e.key === "v" || e.key === "м" || e.code === "KeyV"))) return;
    const t = src();
    if (document.activeElement !== t && document.activeElement && /INPUT|TEXTAREA/.test(document.activeElement.tagName)) return;
    e.preventDefault(); e.stopPropagation();
    if (document.activeElement !== t) t.focus();
    VG.pasteInto(t, addPaths, () => (t.id === "tr-q" ? grow() : count()));
  }, true);
}

VG.modes.tr = {
  init, renderHistory, acceptsImages: true,
  onShow() { setTimeout(() => src().focus(), 60); },
  onDrop: addPaths,
  onDragOver(on) { $("tr-start").classList.toggle("over", on); $("tr-srcPane").classList.toggle("over", on); },
};
})();
