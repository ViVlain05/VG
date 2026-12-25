/* VD — video downloader (ex-VidLoad) */
(() => {
const $ = (id) => document.getElementById("vd-" + id);
const api = (p, b) => VG.api("/vd" + p, b);
const { esc, fmtSize, fmtClock, toast } = VG;
let token = null, jobId = null, pollTimer = null, busy = false, lastPath = null;
let cur = null, seg = null;          // cur = /api/info answer; seg = {start, end, accurate} when only a piece is wanted
const ARROW = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 5.5v6a2.5 2.5 0 0 1-2.5 2.5H6"/><path d="M10 10l-4 4 4 4"/></svg>';   // grey Enter key
let ibarUpd = () => {};
const SITE = { Youtube: "YouTube", YoutubeTab: "YouTube", TikTok: "TikTok", Instagram: "Instagram", Pinterest: "Pinterest", Vimeo: "Vimeo", Twitter: "X" };

function setBusy(b) { busy = b; $("sendBtn").disabled = b; $("sendBtn").innerHTML = b ? '<div class="spin"></div>' : ARROW; }
/* VE is the input line when it's on (body.vd-merged): VD shows only the video card / batch, «Новая ссылка» goes back to VE */
const merged = () => document.body.classList.contains("vd-merged");
const VIDEO_HOST = /(^|\.)(youtube\.com|youtu\.be|instagram\.com|tiktok\.com|pinterest\.[a-z.]+|pin\.it|vimeo\.com|x\.com|twitter\.com|vk\.com|vkvideo\.ru|vk\.ru|rutube\.ru|reddit\.com|redd\.it|facebook\.com|fb\.watch|dzen\.ru|ok\.ru|twitch\.tv|dailymotion\.com|threads\.net|threads\.com|bilibili\.com|likee\.video|soundcloud\.com)$/i;
const VE_WORDS = /(проект|исходник|подкаст|монтаж|смонтир|нарез|нареж|синхрон|папк|склей|свед|topaz|топаз)/i;
function claims(text) {
  const urls = String(text || "").match(/https?:\/\/[^\s,;]+/g) || [];
  if (!urls.length || VE_WORDS.test(text.replace(/https?:\/\/[^\s,;]+/g, " "))) return false;
  return urls.every(u => { try { return VIDEO_HOST.test(new URL(u).hostname); } catch { return false; } });
}
function resetCard() {
  clearInterval(pollTimer); jobId = null; token = null; cur = null; seg = null; batch = null;
  const v = tv(); v.pause(); if (v.dataset.src) { v.removeAttribute("src"); v.dataset.src = ""; v.load(); }
  $("video").classList.add("hidden"); $("video").classList.remove("show", "dl"); $("batch").classList.add("hidden");
}
async function runText(text) {               // VE's line: '' = the card is on screen, otherwise the error for VE to show
  if (busy) return "Ещё ищу прошлую ссылку";
  busy = true;
  try {
    const sp = await api("/api/split", { text });
    if (!sp.links.length) return "Не вижу ссылки — вставь ссылку на видео";
    if (sp.links.length > 1) { resetCard(); VG.switchMode("vd"); runBatch(sp); return ""; }
    const data = await api("/api/info", { url: sp.links[0] });
    if (!data.ok) return data.error || "Не получилось";
    resetCard(); VG.switchMode("vd");
    token = data.token; renderVideo(data);
    if (sp.task) await applyTask(sp.task);
    return "";
  } catch (err) { return "Ошибка: " + err; }
  finally { busy = false; }
}
function showSearch(prefill) {
  if (merged()) {
    resetCard();
    if (VG.mode === "vd") VG.switchMode("ve");
    if (prefill) VG.modes.ve?.prefill?.(prefill);
    return;
  }
  clearInterval(pollTimer); jobId = null; token = null; cur = null; seg = null; batch = null;
  const v = tv(); v.pause(); if (v.dataset.src) { v.removeAttribute("src"); v.dataset.src = ""; v.load(); }
  $("video").classList.remove("show");
  setTimeout(() => {
    $("video").classList.add("hidden"); $("video").classList.remove("dl");
    $("search").classList.remove("hidden");
    requestAnimationFrame(() => $("search").classList.remove("leave"));
    $("batch").classList.add("hidden");
    if (prefill !== undefined) { $("url").value = prefill; ibarUpd(); }
    if (VG.mode === "vd") { $("url").focus(); $("url").select(); }
  }, 220);
  $("msg").textContent = ""; $("msg").className = "msg";
}
async function submit(e) {
  if (e) e.preventDefault();
  const text = $("url").value.trim();
  if (!text || busy) return;
  if (rec) { toast("Сначала останови запись"); return; }
  setBusy(true);
  $("msg").className = "msg"; $("msg").textContent = "Ищу видео…";
  try {
    const sp = await api("/api/split", { text });
    if (!sp.links.length) { $("msg").className = "msg err"; $("msg").textContent = "Не вижу ссылки — вставь ссылку на видео"; return; }
    if (sp.links.length > 1) { $("msg").textContent = ""; runBatch(sp); return; }
    const data = await api("/api/info", { url: sp.links[0] });
    if (!data.ok) { $("msg").className = "msg err"; $("msg").textContent = data.error || "Не получилось"; return; }
    token = data.token; renderVideo(data);
    if (sp.task) await applyTask(sp.task);
  } catch (err) { $("msg").className = "msg err"; $("msg").textContent = "Ошибка: " + err; }
  finally { setBusy(false); }
}
/* ---------- task in the same line: «после 21 секунды», «1080», «только аудио» -> trim applied on the card, quality picked ---------- */
let task = null;                     // {text, understood, ambiguous, notes, pick, quality} of the last applied task
async function applyTask(text) {
  if (!cur) return;
  const r = await api("/api/task", { token, text });
  if (!r.ok) { toast((r.error || "Не понял задачу") + " — выбери сам"); task = null; hintUi(); return; }
  if (r.cover) {                               // «скачать обложку»: the picture right away; the video too only when asked
    const c = await api("/api/cover", { token }).catch(e => ({ ok: false, error: String(e) }));
    toast(c.ok ? "Обложка сохранена: " + c.name : c.error || "Обложка не скачалась");
    refreshFoot();
    if (!r.video) { task = null; hintUi(); return; }
  }
  const t = r.trim;
  if (t && !cur.duration && t.end == null) { toast("Сайт не сообщил длину видео — кусок не выбрать"); }
  task = { text, understood: t ? t.understood : "", ambiguous: !!(t && t.ambiguous), notes: (t && t.notes) || [], source: t && t.source,
           pick: r.pick, quality: r.quality, qlabel: r.quality_label };
  seg = t ? { start: t.start, end: t.end == null ? cur.duration : t.end, accurate: true } : null;
  segUi(); hintUi();
  if (r.pick && !task.ambiguous) {              // «из этого только аудио» / «в 1080» -> straight to the download
    const o = cur.options.find(x => x.key === r.pick.key);
    if (o) setTimeout(() => startDownload(o, r.pick.note), 250);
  }
}
function hintUi() {
  const show = !!(task && task.ambiguous && seg);
  $("qhint").classList.toggle("hidden", !show);
  if (show) $("qhintText").textContent = `Так понял? ${tcs(seg.start)}–${tcs(seg.end)}` + (task.notes.length ? " · " + task.notes.join("; ") : "");
}
let rec = null;
async function micClick() {
  const b = $("mic");
  if (b.classList.contains("busy")) return;
  if (!rec) {
    const r = await VG.voice.start();
    if (!r.ok) { toast(r.error); return; }
    rec = { t0: Date.now(), timer: setInterval(() => { $("recTime").textContent = fmtClock((Date.now() - rec.t0) / 1000); }, 250) };
    $("recTime").textContent = "0:00"; b.classList.add("rec"); b.title = "Остановить запись";
    return;
  }
  clearInterval(rec.timer); rec = null;
  b.classList.remove("rec"); b.classList.add("busy"); b.title = "Расшифровываю…";
  try {
    const r = await VG.voice.stop();
    if (!r.ok) { toast(r.error); return; }
    const said = (r.text || "").trim(), u = $("url"), v = u.value.replace(/\s+$/, "");
    if (said) { u.value = v ? v + " " + said : said; ibarUpd(); }
    u.focus(); u.selectionStart = u.selectionEnd = u.value.length;    // sent only by Enter / the send button
  } finally { b.classList.remove("busy"); b.title = "Надиктовать задачу (текст встанет в строку, отправка — Enter)"; }
}
function cancelRec() { if (!rec) return; clearInterval(rec.timer); rec = null; $("mic").classList.remove("rec"); VG.voice.cancel(); }
function taskUi() {
  const el = $("tunder");
  if (!task) { el.classList.add("hidden"); $("tok").textContent = "Готово — выбрать качество"; return; }
  el.classList.remove("hidden"); el.classList.toggle("warn", task.ambiguous);
  $("tunderText").textContent = (task.ambiguous ? "Проверь, так понял? " : "Понял: ") + task.understood
    + (task.notes.length ? " (" + task.notes.join("; ") + ")" : "") + ` — «${task.text}»`;
  $("tok").textContent = task.ambiguous ? "Да, верно — выбрать качество" : "Готово — выбрать качество";
}
function renderVideo(d) {
  cur = d; seg = null; task = null; segUi(); hintUi();
  const img = $("thumb");
  if (d.thumb) { img.src = d.thumb; img.classList.remove("noimg"); } else { img.removeAttribute("src"); img.classList.add("noimg"); }
  $("qtitle").textContent = d.title; $("btitle").textContent = d.title;
  $("qsub").textContent = [SITE[d.site] || d.site, d.uploader, d.duration ? fmtClock(d.duration) : ""].filter(Boolean).join(" · ");
  renderOptions();
  $("cover").classList.toggle("hidden", !(d.thumb || /youtube/i.test(d.site || "")));
  $("search").classList.add("leave");
  setTimeout(() => {
    $("search").classList.add("hidden");
    $("video").classList.remove("hidden", "dl");
    requestAnimationFrame(() => requestAnimationFrame(() => $("video").classList.add("show")));
  }, 230);
}
function renderOptions() {
  const d = cur;
  const frac = seg && d.duration ? (seg.end - seg.start) / d.duration : 1;
  $("qlist").innerHTML = "";
  d.options.forEach(o => {
    const b = document.createElement("button");
    b.className = "q" + (o.kind === "audio" ? " audio" : "");
    const tag = o.tag ? `<span class="tag${o.kind === "audio" || !/K|HD/.test(o.tag) ? " dim" : ""}">${esc(o.tag)}</span>` : "";
    const right = [o.codec && o.kind === "video" ? o.codec.toUpperCase() : "", o.size ? "≈ " + fmtSize(o.size * frac) : ""].filter(Boolean).join(" · ");
    const pk = task && task.pick && task.pick.key === o.key;
    if (pk) b.classList.add("picked");
    const pn = pk && task.pick.note ? `<span class="pnote">${esc(task.pick.note)}</span>` : "";
    b.innerHTML = `<span><b>${esc(o.label)}</b>${tag}${pn}</span><span class="r">${esc(right)}</span>`;
    b.onclick = () => startDownload(o);
    $("qlist").appendChild(b);
  });
}
function resetPlate() {
  $("barFill").style.width = "0%"; $("bar").classList.remove("indet");
  $("pct").textContent = "0%"; $("pmeta").textContent = "Подготовка…";
  ["perr", "doneActions", "errActions"].forEach(id => $(id).classList.add("hidden"));
  $("pct").classList.remove("hidden");
}
async function startDownload(o, note) {
  resetPlate();
  $("bq").textContent = o.label + (o.tag && o.kind === "video" ? " · " + o.tag : "") + (seg ? ` · кусок ${tcs(seg.start)}–${tcs(seg.end)}` : "") + (note ? ` · ${note}` : "");
  $("video").classList.add("dl");
  const data = await api("/api/download", seg ? { token, key: o.key, start: seg.start, end: seg.end, accurate: seg.accurate } : { token, key: o.key });
  if (!data.ok) { showError(data.error); return; }
  jobId = data.job; clearInterval(pollTimer); pollTimer = setInterval(poll, 350);
}
function showError(text) {
  clearInterval(pollTimer);
  $("bar").classList.remove("indet"); $("pct").classList.add("hidden"); $("pmeta").textContent = "";
  $("perr").textContent = text || "Ошибка"; $("perr").classList.remove("hidden"); $("errActions").classList.remove("hidden");
}
async function poll() {
  if (!jobId) return;
  let j; try { j = await api(`/api/job/${jobId}`); } catch { return; }
  if (!j.ok) return;
  const pct = Math.max(0, Math.min(100, j.percent || 0));
  if (j.state === "downloading" || j.state === "starting") {
    $("bar").classList.toggle("indet", j.state === "starting");
    $("barFill").style.width = pct.toFixed(1) + "%";
    $("pct").textContent = (pct < 10 ? pct.toFixed(1) : Math.floor(pct)) + "%";
    const parts = [];
    if (j.speed) parts.push(fmtSize(j.speed) + "/с");
    if (j.eta != null) parts.push("осталось " + fmtClock(j.eta));
    $("pmeta").textContent = j.state === "starting" ? "Подготовка…" : (parts.join(" · ") || "Загружаю…");
  } else if (j.state === "merging") {
    $("barFill").style.width = "100%"; $("pct").textContent = "99%"; $("pmeta").textContent = "Склеиваю видео и звук…";
  } else if (j.state === "done") {
    clearInterval(pollTimer);
    $("bar").classList.remove("indet"); $("barFill").style.width = "100%"; $("pct").textContent = "Готово";
    $("pmeta").textContent = fmtSize(j.size); lastPath = j.path;
    $("doneActions").classList.remove("hidden");
    if (VG.drawerOpen() && VG.mode === "vd") VG.refreshHistory();
  } else if (j.state === "error") { showError(j.error); }
}
/* ---------- «Вырезать кусок»: low-res preview, storyboard scrubbing, QuickTime-style handles, exact timecodes ---------- */
const tc = (x) => {               // 83.4 -> "1:23.4"
  x = Math.round(Math.max(0, x || 0) * 10) / 10; const h = Math.floor(x / 3600), m = Math.floor(x % 3600 / 60), s = x % 60;
  const ss = (s < 10 ? "0" : "") + s.toFixed(1);
  return h ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
};
const tcs = (x) => tc(x).replace(/\.\d$/, "");
function parseTc(t) {
  t = String(t || "").trim().replace(",", ".");
  if (!t) return null;
  const p = t.split(":").map(Number);
  if (p.some(x => !isFinite(x))) return null;
  return p.reduce((a, x) => a * 60 + x, 0);
}
const TR = { a: 0, b: 0, dur: 0, drag: null, sb: null, frame: 1 / 25 };
const tv = () => $("tvideo");
function segUi() {
  $("seg").classList.toggle("hidden", !seg);
  $("trimBtn").classList.toggle("on", !!seg);
  $("trimBtn").querySelector("span").textContent = seg ? `${tcs(seg.start)}–${tcs(seg.end)}` : "Вырезать кусок";
  $("trimBtn").title = seg ? "Кусок уже выбран — нажми, чтобы поправить" : "Скачать только кусок видео";
  if (seg) $("segText").textContent = tc(seg.end - seg.start);
  if (cur) renderOptions();
}
function sbTile(t) {                // storyboard tile for time t -> css background
  const sb = TR.sb; if (!sb) return null;
  const per = sb.rows * sb.cols, n = Math.floor(t / sb.tile), f = Math.min(sb.frags.length - 1, Math.floor(n / per)), k = n - f * per;
  if (k >= per || k < 0) return null;
  return { url: sb.frags[f], col: k % sb.cols, row: Math.floor(k / sb.cols) };
}
function paintTile(el, t, w, h) {
  const x = sbTile(t);
  if (!x) { el.style.backgroundImage = cur?.thumb ? `url('${cur.thumb}')` : ""; el.style.backgroundSize = "cover"; el.style.backgroundPosition = "center"; return; }
  const sb = TR.sb;
  el.style.backgroundImage = `url('${x.url}')`;
  el.style.backgroundSize = `${sb.cols * w}px ${sb.rows * h}px`;
  el.style.backgroundPosition = `${-x.col * w}px ${-x.row * h}px`;
}
function strip() {
  const box = $("tstrip"), W = box.clientWidth || 800, H = box.clientHeight || 52;
  const ar = TR.sb ? TR.sb.w / TR.sb.h : 16 / 9, tw = Math.max(40, H * ar), n = Math.max(1, Math.ceil(W / tw));
  box.innerHTML = "";
  for (let i = 0; i < n; i++) {
    const d = document.createElement("i"); d.style.width = (100 / n) + "%";
    box.appendChild(d); paintTile(d, (i + .5) * TR.dur / n, W / n, H);
  }
}
function trimPaint() {
  const D = TR.dur || 1, L = TR.a / D * 100, R = TR.b / D * 100;
  $("tsel").style.left = L + "%"; $("tsel").style.width = (R - L) + "%";
  $("tdimL").style.width = L + "%"; $("tdimR").style.left = R + "%";
  const t = tv().currentTime || 0;
  $("tph").style.left = (Math.min(t, D) / D * 100) + "%";
  $("tcur").textContent = tc(t);
  if (document.activeElement !== $("tin")) $("tin").value = tc(TR.a);
  if (document.activeElement !== $("tout")) $("tout").value = tc(TR.b);
  $("tlen").textContent = `Кусок ${tc(TR.b - TR.a)} из ${tcs(D)}`;
}
function setA(x) { TR.a = Math.max(0, Math.min(x, TR.b - 0.2)); trimPaint(); }
function setB(x) { TR.b = Math.min(TR.dur, Math.max(x, TR.a + 0.2)); trimPaint(); }
function seek(t) { const v = tv(); t = Math.max(0, Math.min(TR.dur, t)); if (v.src) { try { v.currentTime = t; } catch {} } else v._t = t; trimPaint(); }
function openTrim() {
  if (!cur) return;
  TR.dur = cur.duration || 0;
  if (!TR.dur) { toast("Сайт не сообщил длину видео — кусок не выбрать"); return; }
  TR.sb = cur.storyboard || null;
  TR.a = seg ? seg.start : 0; TR.b = seg ? seg.end : TR.dur;
  $("tacc").checked = seg ? seg.accurate : true;
  const v = tv(), pv = cur.preview;
  $("tnov").classList.toggle("hidden", !!pv);
  v.classList.toggle("hidden", !pv);
  $("tnote").textContent = pv ? [pv.height ? pv.height + "p превью" : "превью", pv.audio ? "" : "без звука", TR.sb ? "раскадровка YouTube" : ""].filter(Boolean).join(" · ") : (TR.sb ? "раскадровка YouTube" : "");
  if (pv && v.dataset.src !== pv.url) { v.dataset.src = pv.url; v.src = pv.url; v.poster = cur.thumb || ""; $("tspin").classList.remove("hidden"); }
  taskUi();
  $("trim").classList.remove("hidden");
  requestAnimationFrame(() => { $("trim").classList.add("show"); strip(); trimPaint(); });
}
function closeTrim() {
  const v = tv(); v.pause();
  $("trim").classList.remove("show");
  setTimeout(() => $("trim").classList.add("hidden"), 200);
}
function trimDone() {
  const whole = TR.a <= 0.05 && TR.b >= TR.dur - 0.05;
  seg = whole ? null : { start: +TR.a.toFixed(3), end: +TR.b.toFixed(3), accurate: $("tacc").checked };
  if (task) { task.ambiguous = false; task.notes = []; }
  segUi(); hintUi(); closeTrim();
}
function lineT(e) { const r = $("tline").getBoundingClientRect(); return Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * TR.dur; }
function initTrim() {
  const v = tv();
  $("trimBtn").onclick = openTrim; $("segEdit").onclick = openTrim;
  $("segClear").onclick = () => { seg = null; segUi(); hintUi(); };
  $("qhintOk").onclick = () => { if (task) task.ambiguous = false; hintUi(); };
  $("tclose").onclick = closeTrim;
  $("trim").addEventListener("mousedown", (e) => { if (e.target === $("trim")) closeTrim(); });
  $("tok").onclick = trimDone;
  $("treset").onclick = () => { TR.a = 0; TR.b = TR.dur; trimPaint(); };
  $("tplay").onclick = () => togglePlay();
  $("tsetIn").onclick = (e) => { e.preventDefault(); setA(v.currentTime || 0); };
  $("tsetOut").onclick = (e) => { e.preventDefault(); setB(v.currentTime || 0); };
  for (const [id, fn] of [["tin", setA], ["tout", setB]]) {
    const el = $(id);
    const apply = () => { const x = parseTc(el.value); if (x == null) { el.classList.add("bad"); return; } el.classList.remove("bad"); fn(x); seek(id === "tin" ? TR.a : TR.b); };
    el.addEventListener("change", apply);
    el.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); apply(); el.blur(); } e.stopPropagation(); });
  }
  v.addEventListener("loadeddata", () => $("tspin").classList.add("hidden"));
  v.addEventListener("error", () => { $("tspin").classList.add("hidden"); $("tnov").textContent = "Превью не загрузилось — таймкоды и раскадровка работают, кусок скачается точно"; $("tnov").classList.remove("hidden"); });
  v.addEventListener("waiting", () => $("tspin").classList.remove("hidden"));
  v.addEventListener("playing", () => $("tspin").classList.add("hidden"));
  v.addEventListener("timeupdate", () => { if (!v.paused && v.currentTime >= TR.b) { v.pause(); v.currentTime = TR.b; } trimPaint(); });
  v.addEventListener("play", () => $("tplay").classList.add("on"));
  v.addEventListener("pause", () => $("tplay").classList.remove("on"));
  const line = $("tline");
  line.addEventListener("pointerdown", (e) => {
    const h = e.target.dataset.h;
    TR.drag = h || "ph"; line.setPointerCapture(e.pointerId); line.classList.add("drag");
    if (!h) seek(lineT(e));
  });
  line.addEventListener("pointermove", (e) => {
    const t = lineT(e), hov = $("thov");
    hov.classList.remove("hidden");
    const r = line.getBoundingClientRect();
    hov.style.left = Math.max(70, Math.min(r.width - 70, e.clientX - r.left)) + "px";
    $("thtime").textContent = tc(t);
    $("thimg").classList.toggle("hidden", !TR.sb);
    if (TR.sb) paintTile($("thimg"), t, 160, 160 / (TR.sb.w / TR.sb.h));
    if (!TR.drag) return;
    if (TR.drag === "l") { setA(t); seek(TR.a); } else if (TR.drag === "r") { setB(t); seek(TR.b); } else seek(t);
  });
  line.addEventListener("pointerup", () => { TR.drag = null; line.classList.remove("drag"); });
  line.addEventListener("pointerleave", () => { if (!TR.drag) $("thov").classList.add("hidden"); });
  window.addEventListener("resize", () => { if (!$("trim").classList.contains("hidden")) strip(); });
}
function togglePlay() {
  const v = tv(); if (!v.src) return;
  if (v.paused) { if (v.currentTime < TR.a || v.currentTime >= TR.b - 0.05) v.currentTime = TR.a; v.play().catch(() => {}); } else v.pause();
}
function trimKey(e) {
  if ($("trim").classList.contains("hidden")) return false;
  const v = tv(), k = e.key.toLowerCase();
  if (e.key === "Escape") { closeTrim(); return true; }
  if (/INPUT|TEXTAREA/.test(document.activeElement?.tagName || "") && $("trim").contains(document.activeElement)) return true;   // typing a timecode
  else if (e.key === " ") { e.preventDefault(); togglePlay(); }
  else if (k === "i" || k === "ш") setA(v.currentTime || 0);
  else if (k === "o" || k === "щ") setB(v.currentTime || 0);
  else if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); const st = e.altKey ? TR.frame : e.shiftKey ? 5 : 1; seek((v.currentTime || 0) + (e.key === "ArrowLeft" ? -st : st)); }
  else if (e.key === "Enter") trimDone();
  return true;
}

function insertAtCursor(inp, txt) {
  const a = inp.selectionStart ?? inp.value.length, b = inp.selectionEnd ?? a;
  inp.value = inp.value.slice(0, a) + txt + inp.value.slice(b);
  inp.selectionStart = inp.selectionEnd = a + txt.length; ibarUpd();
}
/* ---------- batch: several links + one task for all («из всех только аудио», «из всех 1080», «из всех первые 30 секунд») ---------- */
let batch = null;
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
async function runBatch(sp) {
  const B = batch = { items: sp.links.map((url, i) => ({ i, url, state: "look", pct: 0 })), task: sp.task, auto: sp.quality != null, cover: !!sp.cover, only: !!sp.cover && !sp.video };
  $("search").classList.add("leave");
  setTimeout(() => { $("search").classList.add("hidden"); $("batch").classList.remove("hidden"); }, 230);
  $("bTitle").textContent = `${B.items.length} видео` + (sp.task ? ` · «${sp.task}»` : "");
  $("bDone").classList.add("hidden"); $("blist").innerHTML = "";
  B.items.forEach(it => { it.el = document.createElement("div"); it.el.className = "bitem"; $("blist").appendChild(it.el); bRow(it); });
  bTotal(B);
  // one at a time with a short gap: parallel lookups / back-to-back requests make YouTube ask «are you a bot»
  for (const it of B.items) {
    if (batch !== B) return;
    await bLook(B, it);
    if (it.state === "err") { await sleep(3000); if (batch !== B) return; it.state = "look"; bRow(it); await bLook(B, it); }
    await sleep(GAP);
  }
  await bQueue(B);
}
const GAP = 1500;
async function bQueue(B) {
  if (!B.auto || B.running) return bTotal(B);
  B.running = true;
  try {
    let it;
    while ((it = B.items.find(x => x.state === "queued"))) {      // picks up items re-queued by «Повторить» meanwhile
      if (batch !== B) return;
      await bDownload(B, it, it.pick.key);
      if (it.state === "err" && !it.retried) {              // one quiet retry after a pause (cookies refreshed server-side)
        it.retried = true; it.state = "dl"; bRow(it); await sleep(4000);
        if (batch !== B) return;
        await bDownload(B, it, it.pick.key);
      }
      await sleep(GAP);
    }
  } finally { B.running = false; bTotal(B); }
}
async function bRetry(B, it) {
  if (!B || batch !== B || ["look", "dl", "queued"].includes(it.state)) return;
  it.err = null; it.retried = true;
  if (!it.info) { it.state = "look"; bRow(it); await bLook(B, it); }
  else if (it.key) it.state = B.auto ? "queued" : "ready";
  else it.state = B.auto && it.pick ? "queued" : "ready";
  bRow(it); bTotal(B);
  if (it.state === "queued") { if (B.running) return; await bQueue(B); }
  else if (it.state === "ready" && it.key && !B.auto) await bDownload(B, it, it.key);
}
async function bRetryAll() {
  const B = batch; if (!B) return;
  for (const it of B.items.filter(x => x.state === "err")) { await bRetry(B, it); await sleep(GAP); }
}
async function bLook(B, it) {
  try {
    const d = await api("/api/info", { url: it.url });
    if (batch !== B) return;
    if (!d.ok) { it.state = "err"; it.err = d.error || "Не получилось"; return bRow(it); }
    it.info = d; it.token = d.token;
    if (B.cover) {
      const c = await api("/api/cover", { token: d.token }).catch(e => ({ ok: false, error: String(e) }));
      if (batch !== B) return;
      if (c.ok) it.cover = true;
      else if (B.only) { it.state = "err"; it.err = c.error || "Обложка не скачалась"; bRow(it); return bTotal(B); }
      else it.warn = c.error;
      if (B.only) { it.state = "done"; bRow(it); return bTotal(B); }
    }
    if (B.task) {
      const r = await api("/api/task", { token: d.token, text: B.task });
      if (r.ok) {
        it.pick = r.pick;
        if (r.trim) it.seg = { start: r.trim.start, end: r.trim.end == null ? d.duration : r.trim.end, accurate: true, ambiguous: r.trim.ambiguous };
      } else it.warn = r.error;
    }
    it.state = B.auto && it.pick ? "queued" : "ready";
  } catch (e) { it.state = "err"; it.err = String(e); }
  bRow(it); bTotal(B);
}
function bRow(it) {
  const d = it.info, el = it.el;
  el.classList.toggle("err", it.state === "err"); el.classList.toggle("done", it.state === "done");
  const meta = [];
  if (it.state === "look") meta.push("Ищу видео…");
  if (it.state === "err") meta.push(esc(it.err));
  if (d) meta.push(esc([SITE[d.site] || d.site, d.duration ? fmtClock(d.duration) : ""].filter(Boolean).join(" · ")));
  if (it.seg) meta.push(`<span class="cut">✂ ${tcs(it.seg.start)}–${tcs(it.seg.end)}</span>`);
  if (it.pick) meta.push(esc(it.pick.label) + (it.pick.note ? ` <span class="w">· ${esc(it.pick.note)}</span>` : ""));
  if (it.warn) meta.push(`<span class="w">${esc(it.warn)}</span>`);
  if (it.state === "dl") meta.push(it.pct ? Math.floor(it.pct) + "%" : "Подготовка…");
  if (it.state === "queued") meta.push("в очереди");
  if (it.cover) meta.push("Обложка сохранена");
  if (it.state === "done" && !batch?.only) meta.push("Готово" + (it.size ? " · " + fmtSize(it.size) : ""));
  const th = d && d.thumb ? `style="background-image:url('${esc(d.thumb)}')"` : "";
  el.innerHTML = `<div class="bth" ${th}></div><div class="btx"><span class="bt">${esc(d ? d.title : it.url)}</span><span class="bm">${meta.join(" · ")}</span>
    ${it.state === "ready" && !batch?.auto && d ? '<div class="bqs"></div>' : '<div class="ibar2"><i></i></div>'}</div>
    ${it.state === "err" ? '<button class="bretry" title="Попробовать ещё раз">Повторить</button>' : ""}`;
  const rb = el.querySelector(".bretry"); if (rb) rb.onclick = () => bRetry(batch, it);
  const bar = el.querySelector(".ibar2 i"); if (bar) bar.style.width = (it.state === "done" ? 100 : it.pct || 0) + "%";
  const qs = el.querySelector(".bqs");
  if (qs) d.options.forEach(o => { const b = document.createElement("button"); b.textContent = o.label; b.onclick = () => bDownload(batch, it, o.key); qs.appendChild(b); });
}
function bTotal(B) {
  const live = B.only ? B.items : B.items.filter(it => B.auto ? (it.pick || it.state === "look") : it.started);   // failed items stay in the count
  const done = B.items.filter(it => it.state === "done").length;
  const pct = live.length ? live.reduce((a, it) => a + (it.state === "done" ? 100 : it.pct || 0), 0) / live.length : 0;
  const errs = B.items.filter(it => it.state === "err").length;
  $("bFill").style.width = pct.toFixed(1) + "%";
  $("bRetryAll").classList.toggle("hidden", !errs || B.running || B.items.some(it => ["look", "dl", "queued"].includes(it.state)));
  $("bTotal").textContent = (B.auto || B.only || live.length ? `${done} из ${live.length || B.items.length} готово · ${Math.floor(pct)}%` : "выбери качество у каждого") + (errs ? ` · ошибок: ${errs}` : "");
  const left = B.items.some(it => ["look", "dl", "queued"].includes(it.state));
  $("bDone").classList.toggle("hidden", left || !done);
}
async function bDownload(B, it, key) {
  if (!B || batch !== B) return;
  it.started = true; it.key = key; it.state = "dl"; it.pct = 0; bRow(it); bTotal(B);
  const body = { token: it.token, key };
  if (it.seg) Object.assign(body, { start: it.seg.start, end: it.seg.end, accurate: true });
  const r = await api("/api/download", body);
  if (!r.ok) { it.state = "err"; it.err = r.error; bRow(it); bTotal(B); return; }
  for (;;) {
    await sleep(400);
    if (batch !== B) return;
    let j; try { j = await api(`/api/job/${r.job}`); } catch { continue; }
    if (!j.ok) continue;
    if (j.state === "done") { it.state = "done"; it.pct = 100; it.size = j.size; break; }
    if (j.state === "error") { it.state = "err"; it.err = j.error; break; }
    it.pct = j.state === "merging" ? 99 : Math.max(0, Math.min(100, j.percent || 0));
    bRow(it); bTotal(B);
  }
  bRow(it); bTotal(B);
  if (VG.drawerOpen() && VG.mode === "vd") VG.refreshHistory();
}
function reuse(url) {
  if (merged()) { runText(url).then(err => err && toast(err)); return; }
  if (VG.mode !== "vd") VG.switchMode("vd");
  if (!$("search").classList.contains("hidden")) { $("url").value = url; ibarUpd(); submit(); return; }
  showSearch(url); setTimeout(submit, 260);
}
async function refreshFoot() {
  try {
    const u = await api("/api/update");
    $("ytv").textContent = u.state === "updating" ? "обновляю…" : (u.version || "");
    $("cookiesState").textContent = u.cookies ? "загружены ✓" : "не заданы";
    $("safariState").textContent = u.safari ? "есть ✓" : "нет доступа · открыть";
    $("safariState").classList.toggle("bad", !u.safari);
  } catch {}
}

function renderHistory(box, items) {
  if (!items.length) { box.innerHTML = '<div class="empty">Пока пусто. Скачанные видео появятся здесь.</div>'; return; }
  box.innerHTML = "";
  items.forEach(h => {
    const el = document.createElement("div");
    el.className = "hitem";
    el.title = (h.exists ? "Показать в Finder" : "Файл удалён — нажми, чтобы скачать снова") + "\n" + h.url;
    const th = h.thumb ? `style="background-image:url('/vd/hthumb/${esc(h.thumb)}')"` : "";
    const site = SITE[h.site] || h.site || "";
    const meta = [site, h.quality, h.exists && h.size ? fmtSize(h.size) : ""].filter(Boolean).join(" · ");
    const when = VG.fmtWhen(h.ts);
    el.innerHTML = `<div class="th${h.thumb ? "" : " none"}${h.exists ? "" : " gone"}" ${th}>${h.thumb ? "" : VG.icon.film}</div>
      <div class="tx"><span class="name">${esc(h.title)}</span>
      <span class="meta">${esc(meta)}</span>
      <span class="meta${h.exists ? "" : " gone"}">${esc(h.exists ? when : "файл удалён · " + when)}</span></div>
      <div class="hacts">
        <button data-a="copy" title="Скопировать ссылку">${VG.icon.copy}</button>
        <button data-a="open" title="Открыть ссылку в браузере">${VG.icon.link}</button>
        <button data-a="again" title="Скачать снова">${VG.icon.again}</button>
        <button data-a="del" title="Убрать из истории">${VG.icon.del}</button>
      </div>`;
    el.onclick = (ev) => {
      const a = ev.target.closest("[data-a]")?.dataset.a;
      if (a === "copy") return VG.copy(h.url);
      if (a === "open") return VG.api("/api/open-url", { url: h.url });
      if (a === "del") return VG.deleteHistory(h.id);
      if (a === "again" || !h.exists) { VG.openDrawer(false); reuse(h.url); return; }
      api("/api/reveal", { path: h.path });
    };
    box.appendChild(el);
  });
}

function init() {
  initTrim();
  $("form").addEventListener("submit", submit);
  $("url").addEventListener("paste", (e) => {        // several links pasted on separate lines -> one line, spaces
    const t = (e.clipboardData && e.clipboardData.getData("text")) || "";
    if (!/\n/.test(t)) return;
    e.preventDefault(); insertAtCursor($("url"), t.trim().replace(/\s*\n\s*/g, " "));
  });
  $("bNew").onclick = () => showSearch(""); $("bAgain").onclick = () => showSearch("");
  $("bReveal").onclick = () => api("/api/open-folder", {});
  $("bRetryAll").onclick = bRetryAll;
  $("cover").onclick = async () => {            // the video's cover (YouTube: maxres JPEG) -> Загрузки/VidLoad
    const b = $("cover"), sp = b.querySelector("span");
    if (b.disabled || !token) return;
    b.disabled = true; sp.textContent = "Скачиваю обложку…";
    const r = await api("/api/cover", { token }).catch(e => ({ ok: false, error: String(e) }));
    b.disabled = false; sp.textContent = "Скачать обложку";
    if (!r.ok) { VG.toast(r.error || "Не получилось"); return; }
    VG.toast("Обложка сохранена: " + r.name);
    refreshFoot();
  };
  $("mic").onclick = micClick;
  ibarUpd = VG.ibar($("form"), $("url"));
  $("newLink").onclick = () => showSearch("");
  $("againBtn").onclick = () => showSearch("");
  $("errNew").onclick = () => showSearch("");
  $("retryBtn").onclick = () => { clearInterval(pollTimer); $("video").classList.remove("dl"); };
  $("revealBtn").onclick = () => api("/api/reveal", { path: lastPath });
  $("openFolder").onclick = () => api("/api/open-folder", {});
  $("safariBtn").onclick = async () => {
    const u = await api("/api/update");
    if (u.safari) toast("Куки Safari подхватываются, YouTube должен качаться");
    else { api("/api/fda", {}); toast("Добавь VG в «Полный доступ к диску» и перезапусти VG"); }
  };
  $("updateBtn").onclick = async () => {
    await api("/api/update", {}); toast("Обновляю yt-dlp…");
    const t = setInterval(async () => { const u = await api("/api/update"); refreshFoot();
      if (u.state !== "updating") { clearInterval(t); toast(u.message || "Готово"); } }, 1500);
  };
  $("cookiesBtn").onclick = async () => {
    if (!window.pywebview) return;
    const st = await api("/api/update");
    if (st.cookies && confirm("Cookies уже загружены. Удалить их?")) {
      await api("/api/cookies", { path: null }); refreshFoot(); toast("Cookies удалены"); return;
    }
    const p = await window.pywebview.api.pick_cookies();
    if (!p) return;
    const r = await api("/api/cookies", { path: p });
    toast(r.ok ? "Cookies загружены" : r.error); refreshFoot();
  };
}
async function onKey(e) {
  if (e.key === "Escape" && rec) { cancelRec(); return; }
  if (trimKey(e)) return;
  if (e.key === "Escape") {
    if (!$("video").classList.contains("hidden") && !$("video").classList.contains("dl")) showSearch("");
    else if (!$("batch").classList.contains("hidden") && !batch?.items.some(it => it.state === "dl")) showSearch("");
    return;
  }
  const inp = document.activeElement;
  if (e.metaKey && inp === $("url") && window.pywebview) {
    if (e.key === "v" || e.key === "м") {
      e.preventDefault();
      insertAtCursor(inp, (await window.pywebview.api.paste() || "").trim().replace(/\s*\n\s*/g, " "));
    } else if (e.key === "a" || e.key === "ф") { e.preventDefault(); inp.select(); }
    return;
  }
  if (!$("search").classList.contains("hidden") && inp !== $("url") && !e.metaKey && !e.ctrlKey && e.key.length === 1
      && !VG.drawerOpen()) $("url").focus();
}

VG.modes.vd = {
  init, renderHistory, onKey,
  onShow() { if (!$("search").classList.contains("hidden")) setTimeout(() => $("url").focus(), 120); },
  onDrawer: refreshFoot,
  useUrl(url) { reuse(url); },
  applyTask, claims, runText,
  hasCard: () => !$("video").classList.contains("hidden") || !$("batch").classList.contains("hidden"),
};
})();
