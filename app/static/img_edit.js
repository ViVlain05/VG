/* IMG editor (HIV-14) — edits right on a picture, like Grok Imagine's edit mode:
   * hover highlights detected objects (box + short label; Florence-2 via /img/api/detect, lazy, optional);
     click → a popup under the object: text, «+» reference, «Отменить» / «Готово» → a numbered badge stays on it;
   * manual: drag a box (select tool), brush / lasso to paint or outline any area, eraser, undo / redo, zoom / pan;
   * one «Сгенерировать» sends all edits + optional overall text («Опиши свои правки…») to /img/api/edit as one chat
     message (img.js submitEdit). Badges can be edited (click) and removed (×). Works without detection. */
(() => {
const api = (p, b) => VG.api("/img" + p, b);
const { esc, toast } = VG;
const mediaUrl = (p) => "/cc/api/media?path=" + encodeURIComponent(p);
const sv = (d, f) => `<svg viewBox="0 0 24 24" fill="${f ? "currentColor" : "none"}" stroke="${f ? "none" : "currentColor"}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
const IC = {
  select: sv('<path d="M5 4l13 6.5-5.5 1.6L10.8 18z"/>'),
  brush: sv('<path d="M14.5 4.5l5 5L10 19l-5.5.5L5 14z"/><path d="M12.5 6.5l5 5"/>'),
  lasso: sv('<path d="M12 5c4.4 0 8 2.2 8 5s-3.6 5-8 5-8-2.2-8-5 3.6-5 8-5z" stroke-dasharray="3 2.6"/><path d="M7 14.2c-.9 1.2-.6 2.8.8 3.3 1.3.5 2.2-.4 1.9-1.8"/>'),
  eraser: sv('<path d="M8.5 19.5h11"/><path d="M4.6 14.6l8.8-8.8a2 2 0 0 1 2.8 0l2.8 2.8a2 2 0 0 1 0 2.8L12.5 18H8z"/><path d="M9 10.2l5.6 5.6"/>'),
  hand: sv('<path d="M8 13V6.5a1.5 1.5 0 0 1 3 0V12"/><path d="M11 11V5a1.5 1.5 0 0 1 3 0v6"/><path d="M14 11V6.5a1.5 1.5 0 0 1 3 0V14a6 6 0 0 1-6 6h-.5a6 6 0 0 1-4.6-2.2L4 15.2a1.5 1.5 0 0 1 2.3-1.9L8 15"/>'),
  undo: sv('<path d="M9 7L4.5 11.5 9 16"/><path d="M5 11.5h9a5 5 0 0 1 0 10h-2"/>'),
  redo: sv('<path d="M15 7l4.5 4.5L15 16"/><path d="M19 11.5h-9a5 5 0 0 0 0 10h2"/>'),
  zin: sv('<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.3-4.3M11 8v6M8 11h6"/>'),
  zout: sv('<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.3-4.3M8 11h6"/>'),
  fit: sv('<path d="M4 9V5.5A1.5 1.5 0 0 1 5.5 4H9M15 4h3.5A1.5 1.5 0 0 1 20 5.5V9M20 15v3.5a1.5 1.5 0 0 1-1.5 1.5H15M9 20H5.5A1.5 1.5 0 0 1 4 18.5V15"/>'),
  back: sv('<path d="M14.5 6l-6 6 6 6"/>'),
  plus: sv('<path d="M12 5v14M5 12h14"/>'),
  check: sv('<path d="M5.5 12.5l4.2 4.2 8.8-9.2"/>'),
  x: sv('<path d="M7 7l10 10M17 7L7 17"/>'),
  gen: sv('<path d="M12 3.5l1.9 4.6 4.6 1.9-4.6 1.9L12 16.5l-1.9-4.6L5.5 10l4.6-1.9z"/><path d="M18.5 15.5l.8 1.9 1.9.8-1.9.8-.8 1.9-.8-1.9-1.9-.8 1.9-.8z"/>'),
};
const TOOLS = [["select", "Объекты и рамка (V): наведи и кликни — или протяни рамку"], ["brush", "Кисть (B): закрась область"],
  ["lasso", "Лассо (L): обведи область"], ["eraser", "Ластик (E): стереть закрашенное"], ["hand", "Рука (H или пробел): двигать картинку"]];
const KEYS = { v: "select", "м": "select", b: "brush", "и": "brush", l: "lasso", "д": "lasso", e: "eraser", "у": "eraser", h: "hand", "р": "hand" };
const SIZES = [10, 24, 48];                        // brush diameter in mask pixels (long side 1024)
const MASK_MAX = 1024;
const COLORS = ["#ff5a4f", "#4aa3ff", "#3fcf74", "#ffae1a", "#b46bff", "#19c9c9", "#ff6fbd", "#a0a0a0"];
const states = new Map();                          // path -> editor state (edits survive closing the editor)
let R = null, st = null, opts = null, spaceDown = false, drag = null;

/* ---------- DOM ---------- */
function build() {
  if (R) return;
  const host = document.getElementById("view-img");
  const el = document.createElement("div");
  el.id = "ie"; el.className = "ie hidden";
  el.innerHTML = `
    <div class="ie-top">
      <button type="button" class="ie-back" title="Назад к чату (Esc)">${IC.back}<span>Чат</span></button>
      <div class="ie-title">Редактор</div>
      <div class="ie-det" id="ie-det"></div>
      <div class="ie-zoom" id="ie-zoom">100%</div>
    </div>
    <div class="ie-stage" id="ie-stage">
      <div class="ie-world" id="ie-world"><img class="ie-img" id="ie-img" alt="" draggable="false"><canvas class="ie-paint" id="ie-paint"></canvas></div>
      <div class="ie-ov" id="ie-ov"></div>
      <div class="ie-hl hidden" id="ie-hl"><span class="lb"></span></div>
      <div class="ie-cursor hidden" id="ie-cursor"></div>
      <div class="ie-pop hidden" id="ie-pop">
        <div class="lb"></div>
        <div class="row">
          <button type="button" class="att" title="Приложить картинку-референс для этой правки">${IC.plus}</button>
          <span class="ref hidden"></span>
          <input class="tx" type="text" placeholder="Что сделать здесь?" autocomplete="off" spellcheck="false">
          <button type="button" class="ok" title="Готово (Enter)">${IC.check}</button>
        </div>
        <div class="btns"><button type="button" class="cancel">Отменить</button><button type="button" class="done">Готово</button></div>
      </div>
    </div>
    <div class="ie-tools" id="ie-tools">
      ${TOOLS.map(([k, t]) => `<button type="button" data-tool="${k}" title="${t}">${IC[k]}</button>`).join("")}
      <button type="button" class="sz" data-act="size" title="Размер кисти ([ и ])"><i></i></button>
      <span class="sep"></span>
      <button type="button" data-act="undo" title="Отменить (⌘Z)">${IC.undo}</button>
      <button type="button" data-act="redo" title="Вернуть (⇧⌘Z)">${IC.redo}</button>
      <span class="sep"></span>
      <button type="button" data-act="zin" title="Приблизить (+)">${IC.zin}</button>
      <button type="button" data-act="zout" title="Отдалить (−)">${IC.zout}</button>
      <button type="button" data-act="fit" title="Вписать (0)">${IC.fit}</button>
    </div>
    <form class="ie-dock" id="ie-dock" autocomplete="off">
      <div class="ie-sum" id="ie-sum"></div>
      <div class="ie-field">
        <textarea id="ie-text" rows="1" placeholder="Опиши свои правки…"></textarea>
        <button type="submit" class="ie-gen" id="ie-gen" title="Применить все правки (⌘Enter)">${IC.gen}<span>Сгенерировать</span></button>
      </div>
      <div class="ie-opts">
        <button type="button" class="ie-sw" id="ie-comp" title="Вставить результат только в отмеченные места — остальное останется пиксель в пиксель"><i></i><span>Остальное не трогать</span></button>
        <button type="button" class="ie-mode" id="ie-mode" title="Как передать правки в FLUX: рамки (родной формат Klein) или копия с цветной разметкой"></button>
        <span class="ie-hint" id="ie-hint"></span>
      </div>
    </form>`;
  host.appendChild(el);
  const q = (id) => el.querySelector("#" + id);
  R = { el, stage: q("ie-stage"), world: q("ie-world"), img: q("ie-img"), paint: q("ie-paint"), ov: q("ie-ov"), hl: q("ie-hl"),
        cursor: q("ie-cursor"), pop: q("ie-pop"), det: q("ie-det"), zoom: q("ie-zoom"), tools: q("ie-tools"), dock: q("ie-dock"),
        sum: q("ie-sum"), text: q("ie-text"), gen: q("ie-gen"), comp: q("ie-comp"), mode: q("ie-mode"), hint: q("ie-hint") };
  R.ctx = R.paint.getContext("2d");
  el.querySelector(".ie-back").onclick = close;
  R.tools.onclick = (e) => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.tool) setTool(b.dataset.tool);
    else act(b.dataset.act);
  };
  R.stage.addEventListener("pointerdown", onDown);
  R.stage.addEventListener("pointermove", onMove);
  R.stage.addEventListener("pointerup", onUp);
  R.stage.addEventListener("pointercancel", onUp);
  R.stage.addEventListener("pointerleave", () => { R.hl.classList.add("hidden"); R.cursor.classList.add("hidden"); });
  R.stage.addEventListener("wheel", onWheel, { passive: false });
  R.stage.addEventListener("gesturestart", (e) => e.preventDefault());
  R.ov.addEventListener("click", onBadge);
  R.ov.addEventListener("pointerdown", (e) => { if (e.target.closest(".ie-badge")) e.stopPropagation(); });
  R.pop.addEventListener("pointerdown", (e) => e.stopPropagation());
  R.pop.querySelector(".cancel").onclick = popCancel;
  R.pop.querySelector(".done").onclick = popDone;
  R.pop.querySelector(".ok").onclick = popDone;
  R.pop.querySelector(".att").onclick = popAttach;
  R.pop.querySelector(".ref").onclick = (e) => { if (e.target.closest("[data-x]") && st.pending) { st.pending.ref = null; renderPop(); } };
  const tx = R.pop.querySelector(".tx");
  tx.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); popDone(); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); popCancel(); }
    e.stopPropagation();
  });
  tx.addEventListener("input", () => { if (st.pending) st.pending.text = tx.value; });
  R.text.addEventListener("input", () => {
    st.text = R.text.value; autosize();
    if (!st.compTouched) st.composite = !st.text.trim();       // overall changes must not be clipped back
    renderDock();
  });
  R.text.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || (!e.shiftKey && !e.isComposing))) { e.preventDefault(); generate(); }
    else if (e.key === "Escape") { e.preventDefault(); R.text.blur(); }
    e.stopPropagation();
  });
  R.dock.onsubmit = (e) => { e.preventDefault(); generate(); };
  R.comp.onclick = () => { st.composite = !st.composite; st.compTouched = true; renderDock(); };
  R.mode.onclick = () => { st.mode = st.mode === "boxes" ? "annotated" : "boxes"; renderDock(); };
  VG.bindImagePaste(tx, (paths) => { if (st.pending) { st.pending.ref = paths[0]; renderPop(); } });
  window.addEventListener("resize", () => { if (isOpen()) fit(); });
  document.addEventListener("keyup", (e) => { if (e.code === "Space") { spaceDown = false; R && R.stage.classList.remove("panning"); } });
}

/* ---------- open / close ---------- */
function isOpen() { return !!(R && !R.el.classList.contains("hidden")); }
function open(path, o) {
  build();
  opts = o || {};
  st = states.get(path);
  if (!st) {
    st = { path, nat: null, objects: null, detStatus: "idle", detNote: "", regions: [], draft: null, draftBox: null, tool: "select",
           size: 1, z: 1, tx: 0, ty: 0, base: { w: 1, h: 1 }, hist: [], fut: [], composite: true, compTouched: false, mode: "boxes",
           text: "", pending: null, lasso: null };
    states.set(path, st);
  }
  R.el.classList.remove("hidden");
  document.body.classList.add("ie-open");
  R.text.value = st.text; autosize();
  R.img.onload = () => {
    st.nat = { w: R.img.naturalWidth, h: R.img.naturalHeight };
    const k = Math.min(1, MASK_MAX / Math.max(st.nat.w, st.nat.h));
    st.mw = Math.max(1, Math.round(st.nat.w * k)); st.mh = Math.max(1, Math.round(st.nat.h * k));
    if (R.paint.width !== st.mw || R.paint.height !== st.mh) { R.paint.width = st.mw; R.paint.height = st.mh; }
    fit(); redraw();
  };
  R.img.src = mediaUrl(path);
  setTool(st.tool); renderDock(); renderDet();
  closePopUI();
  if (st.objects == null && st.detStatus !== "loading") detect();
}
function close() {
  if (!R) return;
  if (st && st.pending) popCancel();
  R.el.classList.add("hidden");
  document.body.classList.remove("ie-open");
  R.hl.classList.add("hidden");
  setTimeout(() => document.getElementById("img-text")?.focus(), 50);
}
async function detect() {
  const s = st;
  s.detStatus = "loading"; renderDet();
  let r;
  try { r = await api("/api/detect", { path: s.path }); } catch { r = { ok: false, note: "Распознавание не ответило — работают кисть и лассо" }; }
  s.objects = (r && r.objects) || [];
  s.detStatus = r && r.ok ? "ok" : "off";
  s.detNote = (r && r.note) || "";
  if (s === st) renderDet();
}
function renderDet() {
  if (!R || !st) return;
  const d = R.det;
  if (st.detStatus === "loading") { d.className = "ie-det busy"; d.innerHTML = "<i></i>Ищу объекты…"; }
  else if (st.detStatus === "ok") {
    d.className = "ie-det ok";
    d.textContent = st.objects.length ? `Объектов: ${st.objects.length} — наведи и кликни` : "Объекты не нашлись — выдели рамкой, кистью или лассо";
  } else if (st.detStatus === "off") { d.className = "ie-det off"; d.textContent = st.detNote || "Без распознавания — рамка, кисть и лассо работают"; }
  else d.className = "ie-det hidden";
}

/* ---------- geometry ---------- */
function fit() {
  if (!st || !st.nat) return;
  const r = R.stage.getBoundingClientRect();
  const k = Math.min((r.width - 48) / st.nat.w, (r.height - 40) / st.nat.h, 2);
  st.base = { w: Math.max(40, st.nat.w * k), h: Math.max(40, st.nat.h * k) };
  st.z = 1; st.tx = (r.width - st.base.w) / 2; st.ty = (r.height - st.base.h) / 2;
  apply();
}
function apply() {
  R.world.style.width = st.base.w + "px"; R.world.style.height = st.base.h + "px";
  R.world.style.transform = `translate(${st.tx}px, ${st.ty}px) scale(${st.z})`;
  R.zoom.textContent = Math.round(100 * st.z * st.base.w / (st.nat ? st.nat.w : st.base.w)) + "%";
  renderOv();
  if (st.pending) placePop();
}
function zoomAt(f, cx, cy) {
  const r = R.stage.getBoundingClientRect();
  const z = Math.max(0.5, Math.min(8, st.z * f));
  const px = cx - r.left, py = cy - r.top;
  st.tx = px - (px - st.tx) * (z / st.z); st.ty = py - (py - st.ty) * (z / st.z); st.z = z;
  apply();
}
const toN = (e) => {                               // client -> 0..1 image coords
  const r = R.img.getBoundingClientRect();
  return { x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height };
};
const toS = (x, y) => {                            // 0..1 -> stage px
  return { x: st.tx + x * st.base.w * st.z, y: st.ty + y * st.base.h * st.z };
};
const inside = (n) => n.x >= 0 && n.y >= 0 && n.x <= 1 && n.y <= 1;
function hitObject(n) {
  let best = null, ba = 9;
  for (const o of st.objects || []) {
    const [x0, y0, x1, y1] = o.box;
    if (n.x >= x0 && n.x <= x1 && n.y >= y0 && n.y <= y1) { const a = (x1 - x0) * (y1 - y0); if (a < ba) { ba = a; best = o; } }
  }
  return best;
}

/* ---------- overlay: region outlines, badges, hover ---------- */
function renderOv() {
  if (!st) return;
  let h = "";
  st.regions.forEach((r, i) => {
    const a = toS(r.box[0], r.box[1]), b = toS(r.box[2], r.box[3]), c = COLORS[i % COLORS.length];
    if (r.kind === "box") h += `<div class="ie-rbox" style="left:${a.x}px;top:${a.y}px;width:${b.x - a.x}px;height:${b.y - a.y}px;border-color:${c}"></div>`;
    const bx = Math.max(4, a.x), by = Math.max(4, a.y - 30);
    h += `<div class="ie-badge" data-i="${i}" style="left:${bx}px;top:${by}px"><b style="background:${c}">${i + 1}</b><span data-e="${i}" title="Изменить правку">${esc(r.text)}</span>${r.ref ? `<img alt="" src="${mediaUrl(r.ref)}">` : ""}<button type="button" data-x="${i}" title="Убрать правку">${IC.x}</button></div>`;
  });
  R.ov.innerHTML = h;
}
function showHl(box, label, dashed) {
  const a = toS(box[0], box[1]), b = toS(box[2], box[3]);
  Object.assign(R.hl.style, { left: a.x + "px", top: a.y + "px", width: (b.x - a.x) + "px", height: (b.y - a.y) + "px" });
  R.hl.classList.toggle("dash", !!dashed);
  const lb = R.hl.querySelector(".lb");
  lb.textContent = label || ""; lb.classList.toggle("hidden", !label);
  R.hl.classList.remove("hidden");
}
function onBadge(e) {
  const x = e.target.closest("[data-x]");
  if (x) { snap(); st.regions.splice(+x.dataset.x, 1); closePopUI(); renderOv(); redraw(); renderDock(); return; }
  const ed = e.target.closest(".ie-badge");
  if (ed) {
    const i = +ed.dataset.i, r = st.regions[i];
    st.pending = { kind: r.kind, box: r.box, label: r.label, text: r.text, ref: r.ref || null, edit: i };
    openPop();
  }
}

/* ---------- painting ---------- */
function newCanvas() { const c = document.createElement("canvas"); c.width = st.mw; c.height = st.mh; return c; }
function cloneC(c) { const d = newCanvas(); d.getContext("2d").drawImage(c, 0, 0); return d; }
let scratch = null;
function tint(c, color, alpha) {
  if (!scratch) scratch = document.createElement("canvas");
  if (scratch.width !== c.width || scratch.height !== c.height) { scratch.width = c.width; scratch.height = c.height; }
  const s = scratch.getContext("2d");
  s.globalCompositeOperation = "source-over"; s.clearRect(0, 0, c.width, c.height); s.drawImage(c, 0, 0);
  s.globalCompositeOperation = "source-in"; s.fillStyle = color; s.fillRect(0, 0, c.width, c.height);
  R.ctx.globalAlpha = alpha; R.ctx.drawImage(scratch, 0, 0); R.ctx.globalAlpha = 1;
}
function redraw() {
  if (!st || !st.mw) return;
  const g = R.ctx;
  g.clearRect(0, 0, st.mw, st.mh);
  st.regions.forEach((r, i) => { if (r.kind === "mask" && r.canvas) tint(r.canvas, COLORS[i % COLORS.length], 0.38); });
  if (st.draft) tint(st.draft, getComputedStyle(document.documentElement).getPropertyValue("--cc").trim() || "#ff8a3d", 0.5);   // brush draft follows the accent
  if (st.lasso && st.lasso.length > 1) {
    g.save(); g.strokeStyle = "#fff"; g.lineWidth = Math.max(1.5, st.mw / 500); g.setLineDash([6, 5]);
    g.beginPath(); st.lasso.forEach((p, k) => (k ? g.lineTo(p.x * st.mw, p.y * st.mh) : g.moveTo(p.x * st.mw, p.y * st.mh)));
    g.stroke(); g.restore();
  }
}
function growBox(b, x, y, r) {
  const n = [Math.max(0, x - r), Math.max(0, y - r), Math.min(1, x + r), Math.min(1, y + r)];
  return b ? [Math.min(b[0], n[0]), Math.min(b[1], n[1]), Math.max(b[2], n[2]), Math.max(b[3], n[3])] : n;
}
function strokeTo(c, a, b, erase) {
  const g = c.getContext("2d");
  g.save();
  g.globalCompositeOperation = erase ? "destination-out" : "source-over";
  g.strokeStyle = g.fillStyle = "#fff"; g.lineCap = g.lineJoin = "round";
  g.lineWidth = SIZES[st.size] * Math.max(st.mw, st.mh) / MASK_MAX;
  g.beginPath(); g.moveTo(a.x * st.mw, a.y * st.mh); g.lineTo(b.x * st.mw + 0.01, b.y * st.mh); g.stroke();
  g.restore();
}
function maskBox(c) {                              // tight bbox of painted pixels (after erasing too)
  const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
  let x0 = c.width, y0 = c.height, x1 = -1, y1 = -1;
  for (let y = 0; y < c.height; y += 2) for (let x = 0; x < c.width; x += 2) {
    if (d[(y * c.width + x) * 4 + 3] > 24) { if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; }
  }
  if (x1 < 0) return null;
  return [x0 / c.width, y0 / c.height, Math.min(1, (x1 + 2) / c.width), Math.min(1, (y1 + 2) / c.height)];
}

/* ---------- undo / redo ---------- */
const snapState = () => ({ regions: st.regions.map(r => Object.assign({}, r)), draft: st.draft ? cloneC(st.draft) : null, draftBox: st.draftBox });
function snap() { st.hist.push(snapState()); if (st.hist.length > 40) st.hist.shift(); st.fut = []; }
function restore(s) { st.regions = s.regions; st.draft = s.draft; st.draftBox = s.draftBox; closePopUI(); renderOv(); redraw(); renderDock(); }
function undo() { if (!st.hist.length) return; st.fut.push(snapState()); restore(st.hist.pop()); }
function redo() { if (!st.fut.length) return; st.hist.push(snapState()); restore(st.fut.pop()); }

/* ---------- pointer ---------- */
function setTool(t) {
  st && (st.tool = t);
  R.tools.querySelectorAll("[data-tool]").forEach(b => b.classList.toggle("on", b.dataset.tool === t));
  R.stage.dataset.tool = t;
  R.tools.querySelector(".sz i").style.setProperty("--d", (6 + st.size * 5) + "px");
  R.hl.classList.add("hidden");
  if (t !== "brush" && t !== "eraser") R.cursor.classList.add("hidden");
  R.hint.textContent = { select: "Наведи на объект и кликни — или протяни рамку", brush: "Закрась, что поменять — потом напиши правку",
    lasso: "Обведи область — потом напиши правку", eraser: "Сотри лишнее у закрашенной области", hand: "Тяни картинку; щипок или ⌘ + колесо — масштаб" }[t] || "";
}
function act(a) {
  if (a === "undo") undo(); else if (a === "redo") redo();
  else if (a === "zin") { const r = R.stage.getBoundingClientRect(); zoomAt(1.25, r.left + r.width / 2, r.top + r.height / 2); }
  else if (a === "zout") { const r = R.stage.getBoundingClientRect(); zoomAt(0.8, r.left + r.width / 2, r.top + r.height / 2); }
  else if (a === "fit") fit();
  else if (a === "size") { st.size = (st.size + 1) % SIZES.length; setTool(st.tool); }
}
function onDown(e) {
  if (!st || !st.nat || e.button > 1) return;
  if (e.target.closest(".ie-badge") || e.target.closest(".ie-pop")) return;
  R.stage.setPointerCapture(e.pointerId);
  const n = toN(e);
  if (e.button === 1 || spaceDown || st.tool === "hand") { drag = { kind: "pan", x: e.clientX, y: e.clientY, tx: st.tx, ty: st.ty }; R.stage.classList.add("panning"); return; }
  if (st.tool === "select") { drag = { kind: "sel", n0: n, x: e.clientX, y: e.clientY, moved: false }; return; }
  if (!inside(n) && st.tool !== "lasso") return;
  if (st.pending && st.pending.kind !== "mask") popCancel();
  snap();
  if (st.tool === "brush") {
    if (!st.draft) st.draft = newCanvas();
    strokeTo(st.draft, n, n, false);
    st.draftBox = growBox(st.draftBox, n.x, n.y, SIZES[st.size] / MASK_MAX);
    drag = { kind: "paint", last: n };
  } else if (st.tool === "eraser") {
    let tgt = st.draft;
    if (!tgt) {                                    // no draft: erase from the painted region under the pointer
      const i = st.regions.findIndex(r => r.kind === "mask" && n.x >= r.box[0] && n.x <= r.box[2] && n.y >= r.box[1] && n.y <= r.box[3]);
      if (i >= 0) { st.regions[i] = Object.assign({}, st.regions[i], { canvas: cloneC(st.regions[i].canvas) }); tgt = st.regions[i].canvas; drag = { kind: "erase", last: n, region: i }; }
    } else drag = { kind: "erase", last: n, region: -1 };
    if (!tgt) { st.hist.pop(); return; }
    strokeTo(tgt, n, n, true);
  } else if (st.tool === "lasso") {
    st.lasso = [n]; drag = { kind: "lasso" };
  }
  redraw();
}
function onMove(e) {
  if (!st || !st.nat) return;
  const n = toN(e);
  if (st.tool === "brush" || st.tool === "eraser") {
    const d = SIZES[st.size] / MASK_MAX * Math.max(st.base.w, st.base.h) * st.z;
    const r = R.stage.getBoundingClientRect();
    Object.assign(R.cursor.style, { width: d + "px", height: d + "px", left: (e.clientX - r.left - d / 2) + "px", top: (e.clientY - r.top - d / 2) + "px" });
    R.cursor.classList.toggle("hidden", !inside(n) || spaceDown);
    R.cursor.classList.toggle("er", st.tool === "eraser");
  }
  if (!drag) {
    if (st.tool === "select" && !spaceDown && !st.pending) {
      const o = inside(n) ? hitObject(n) : null;
      if (o) showHl(o.box, o.label); else R.hl.classList.add("hidden");
    }
    return;
  }
  if (drag.kind === "pan") { st.tx = drag.tx + e.clientX - drag.x; st.ty = drag.ty + e.clientY - drag.y; apply(); return; }
  if (drag.kind === "sel") {
    if (Math.abs(e.clientX - drag.x) + Math.abs(e.clientY - drag.y) > 6) drag.moved = true;
    if (drag.moved) {
      const b = [Math.min(drag.n0.x, n.x), Math.min(drag.n0.y, n.y), Math.max(drag.n0.x, n.x), Math.max(drag.n0.y, n.y)].map(v => Math.max(0, Math.min(1, v)));
      drag.box = b; showHl(b, "", true);
    }
    return;
  }
  if (drag.kind === "paint") {
    strokeTo(st.draft, drag.last, n, false);
    st.draftBox = growBox(st.draftBox, n.x, n.y, SIZES[st.size] / MASK_MAX);
    drag.last = n; redraw(); return;
  }
  if (drag.kind === "erase") {
    const c = drag.region >= 0 ? st.regions[drag.region].canvas : st.draft;
    strokeTo(c, drag.last, n, true); drag.last = n; redraw(); return;
  }
  if (drag.kind === "lasso") { const p = { x: Math.max(0, Math.min(1, n.x)), y: Math.max(0, Math.min(1, n.y)) }; st.lasso.push(p); redraw(); }
}
function onUp(e) {
  if (!drag) return;
  const d = drag; drag = null;
  R.stage.classList.remove("panning");
  try { R.stage.releasePointerCapture(e.pointerId); } catch {}
  if (d.kind === "sel") {
    if (d.moved && d.box && d.box[2] - d.box[0] > 0.01 && d.box[3] - d.box[1] > 0.01) {
      st.pending = { kind: "box", box: d.box, label: "", text: "", ref: null, edit: null }; openPop(); return;
    }
    const n = d.n0;
    const o = inside(n) ? hitObject(n) : null;
    if (o) { st.pending = { kind: "box", box: o.box, label: o.label, text: "", ref: null, edit: null }; R.hl.classList.add("hidden"); openPop(); }
    else if (st.pending) popCancel();
    return;
  }
  if (d.kind === "lasso") {
    const pts = st.lasso || []; st.lasso = null;
    if (pts.length < 3) { st.hist.pop(); redraw(); return; }
    if (!st.draft) st.draft = newCanvas();
    const g = st.draft.getContext("2d");
    g.save(); g.fillStyle = "#fff"; g.beginPath();
    pts.forEach((p, k) => (k ? g.lineTo(p.x * st.mw, p.y * st.mh) : g.moveTo(p.x * st.mw, p.y * st.mh)));
    g.closePath(); g.fill(); g.restore();
    pts.forEach(p => { st.draftBox = growBox(st.draftBox, p.x, p.y, 0); });
  }
  if (d.kind === "erase" && d.region >= 0) {
    const r = st.regions[d.region], b = maskBox(r.canvas);
    if (!b) st.regions.splice(d.region, 1); else r.box = b;
    renderOv(); redraw(); renderDock(); return;
  }
  if (d.kind === "paint" || d.kind === "lasso" || d.kind === "erase") {
    if (st.draft) {
      const b = maskBox(st.draft);
      if (!b) { st.draft = null; st.draftBox = null; closePopUI(); redraw(); return; }
      st.draftBox = b;
      if (!st.pending || st.pending.kind !== "mask" || st.pending.edit != null) st.pending = { kind: "mask", box: b, label: "", text: (st.pending && st.pending.kind === "mask" && st.pending.edit == null) ? st.pending.text : "", ref: null, edit: null };
      else st.pending.box = b;
      openPop();
    }
    redraw();
  }
}
function onWheel(e) {
  if (!st || !st.nat) return;
  e.preventDefault();
  if (e.ctrlKey || e.metaKey) zoomAt(Math.exp(-e.deltaY * (e.ctrlKey ? 0.012 : 0.002)), e.clientX, e.clientY);
  else { st.tx -= e.deltaX; st.ty -= e.deltaY; apply(); }
}

/* ---------- popup ---------- */
function openPop() { renderPop(); R.pop.classList.remove("hidden"); placePop(); setTimeout(() => { const t = R.pop.querySelector(".tx"); t.focus(); t.select(); }, 20); }
function renderPop() {
  const p = st.pending; if (!p) return;
  R.pop.querySelector(".lb").textContent = p.label ? p.label : p.kind === "mask" ? "Выделенная область" : "Рамка";
  R.pop.querySelector(".tx").value = p.text || "";
  const rf = R.pop.querySelector(".ref");
  rf.classList.toggle("hidden", !p.ref);
  rf.innerHTML = p.ref ? `<img alt="" src="${mediaUrl(p.ref)}" title="${esc(p.ref)}"><button type="button" data-x="1" title="Убрать референс">${IC.x}</button>` : "";
  R.pop.querySelector(".done").textContent = p.edit != null ? "Сохранить" : "Готово";
  if (p.kind === "box") showHl(p.box, p.label, !p.label);
}
function placePop() {
  const p = st.pending; if (!p) return;
  const r = R.stage.getBoundingClientRect(), w = R.pop.offsetWidth || 320, h = R.pop.offsetHeight || 110;
  const a = toS(p.box[0], p.box[1]), b = toS(p.box[2], p.box[3]);
  let x = (a.x + b.x) / 2 - w / 2, y = b.y + 10;
  if (y + h > r.height - 8) y = Math.max(8, a.y - h - 10);
  if (y < 8) y = Math.min(r.height - h - 8, b.y - h - 10);
  x = Math.max(8, Math.min(r.width - w - 8, x));
  R.pop.style.left = x + "px"; R.pop.style.top = y + "px";
}
function closePopUI() { if (!R) return; if (st) st.pending = null; R.pop.classList.add("hidden"); R.hl.classList.add("hidden"); }
function popCancel() {
  const p = st.pending;
  if (p && p.kind === "mask" && p.edit == null && st.draft) { snap(); st.draft = null; st.draftBox = null; redraw(); }
  closePopUI();
}
function popDone() {
  const p = st.pending; if (!p) return;
  const text = R.pop.querySelector(".tx").value.trim();
  if (!text) { R.pop.classList.remove("shake"); void R.pop.offsetWidth; R.pop.classList.add("shake"); R.pop.querySelector(".tx").focus(); return; }
  snap();
  if (p.edit != null) Object.assign(st.regions[p.edit], { text, ref: p.ref || null });
  else if (p.kind === "mask") {
    if (st.regions.length >= 8) { toast("Не больше 8 правок за раз"); st.hist.pop(); return; }
    st.regions.push({ kind: "mask", box: st.draftBox || p.box, label: "", text, ref: p.ref || null, canvas: st.draft });
    st.draft = null; st.draftBox = null;
  } else {
    if (st.regions.length >= 8) { toast("Не больше 8 правок за раз"); st.hist.pop(); return; }
    st.regions.push({ kind: "box", box: p.box, label: p.label || "", text, ref: p.ref || null });
  }
  closePopUI(); renderOv(); redraw(); renderDock();
}
async function popAttach() {
  if (!window.pywebview?.api?.pick_any) { toast("Перетащи картинку на окно или вставь ⌘V в поле правки"); return; }
  const got = await window.pywebview.api.pick_any(null);
  const p = (got || []).find(x => /\.(png|jpe?g|webp|gif)$/i.test(x));
  if (p && st.pending) { st.pending.ref = p; renderPop(); }
  else if ((got || []).length) toast("Нужна картинка PNG / JPG / WebP");
}

/* ---------- dock ---------- */
function autosize() { const t = R.text; t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 120) + "px"; t.classList.toggle("scroll", t.scrollHeight > 122); }
function renderDock() {
  const n = st.regions.length;
  R.sum.innerHTML = n ? st.regions.map((r, i) => `<span class="ie-chip" data-i="${i}"><b style="background:${COLORS[i % COLORS.length]}">${i + 1}</b>${esc(r.text)}</span>`).join("") : "";
  R.sum.classList.toggle("hidden", !n);
  R.sum.onclick = (e) => { const c = e.target.closest(".ie-chip"); if (c) onBadge({ target: R.ov.querySelector(`.ie-badge[data-i="${c.dataset.i}"]`) || c }); };
  R.comp.classList.toggle("on", !!st.composite && n > 0);
  R.comp.disabled = !n;
  R.mode.textContent = st.mode === "boxes" ? "Способ: рамки" : "Способ: разметка";
  R.gen.disabled = !n && !st.text.trim();
  R.gen.querySelector("span").textContent = n ? `Сгенерировать · ${n}` : "Сгенерировать";
}
let sending = false;
async function generate() {
  if (sending || !st) return;
  if (st.pending && R.pop.querySelector(".tx").value.trim()) popDone();
  if (!st.regions.length && !st.text.trim()) { toast("Отметь, что поменять, или опиши правки"); return; }
  sending = true; R.gen.classList.add("loading");
  const body = {
    source: st.path, text: st.text.trim(), composite: !!st.composite && st.regions.length > 0, mode: st.mode,
    regions: st.regions.map(r => ({ kind: r.kind, box: r.box.map(v => Math.round(v * 10000) / 10000), text: r.text, label: r.label,
                                    ref: r.ref || undefined, mask: r.kind === "mask" && r.canvas ? r.canvas.toDataURL("image/png") : undefined })),
  };
  try {
    const ok = opts && opts.submit ? await opts.submit(body) : false;
    if (ok) { states.delete(st.path); close(); }
  } finally { sending = false; R.gen.classList.remove("loading"); }
}

/* ---------- keys ---------- */
function onKey(e) {
  const a = document.activeElement, typing = a && (a.tagName === "INPUT" || a.tagName === "TEXTAREA");
  if (e.metaKey && typing && window.pywebview && (e.key === "v" || e.key === "м")) {
    e.preventDefault();
    VG.pasteInto(a, (paths) => { if (a === R.pop.querySelector(".tx") && st.pending) { st.pending.ref = paths[0]; renderPop(); } else toast("Картинку приложи к правке: кликни объект и вставь ⌘V в его поле"); },
                 () => a.dispatchEvent(new Event("input")));
    return;
  }
  if (e.metaKey && typing && (e.key === "a" || e.key === "ф")) { e.preventDefault(); a.select(); return; }
  if (typing) return;
  if (e.metaKey && (e.key === "z" || e.key === "я")) { e.preventDefault(); e.shiftKey ? redo() : undo(); return; }
  if (e.metaKey && e.key === "Enter") { e.preventDefault(); generate(); return; }
  if (e.metaKey || e.ctrlKey) return;
  if (e.code === "Space") { e.preventDefault(); spaceDown = true; R.stage.classList.add("panning"); return; }
  const k = e.key.toLowerCase();
  if (KEYS[k]) { setTool(KEYS[k]); return; }
  if (k === "[" || k === "х") { st.size = Math.max(0, st.size - 1); setTool(st.tool); return; }
  if (k === "]" || k === "ъ") { st.size = Math.min(SIZES.length - 1, st.size + 1); setTool(st.tool); return; }
  if (k === "+" || k === "=") { act("zin"); return; }
  if (k === "-") { act("zout"); return; }
  if (k === "0") { act("fit"); return; }
  if ((e.key === "Backspace" || e.key === "Delete") && st.regions.length && !st.pending) { snap(); st.regions.pop(); renderOv(); redraw(); renderDock(); return; }
  if (e.key.length === 1 && !st.pending) R.text.focus();
}
function onEscape() {
  if (st && st.pending) { popCancel(); return true; }
  close(); return true;
}
function onDrop(paths) {
  const p = (paths || []).find(x => /\.(png|jpe?g|webp|gif)$/i.test(x));
  if (st && st.pending && p) { st.pending.ref = p; renderPop(); return true; }
  if (p) { toast("Кликни объект и брось картинку на его правку — она станет референсом"); return true; }
  return false;
}

VG.imgEditor = { open, close, isOpen, onKey, onEscape, onDrop, _state: () => st };
})();
