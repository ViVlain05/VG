/* Looking at a file in a window inside VG (Dima, 2026-12-25): photos of any format, video (player.js), PDF, Word, Excel, slides,
   text, archives. Files of the server, Yandex Disk and this computer alike; app/disk_view.py gives the bytes.
   Word, slides and old formats are drawn in a closed frame: nothing inside a document can reach VG or the internet. */
(() => {
const { esc, fmtSize, toast } = VG, api = (p, b) => VG.api("/api/disks" + p, b);
const S = (p) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${p}</svg>`;
const IC = { x: S('<path d="M6 6l12 12M18 6L6 18"/>'), plus: S('<path d="M12 6v12M6 12h12"/>'), minus: S('<path d="M6 12h12"/>'), left: S('<path d="M14.500 6l-6 6 6 6"/>'), right: S('<path d="M9.500 6l6 6-6 6"/>'),
  app: S('<path d="M14 4.500h5.500V10"/><path d="M19.500 4.500 11 13"/><path d="M17 13.500V19a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1h5.500"/>'), down: S('<path d="M12 4v11M7 10l5 5 5-5M5 20h14"/>'), link: S('<path d="M10 14a4 4 0 0 0 5.700 0l3-3A4 4 0 0 0 13 5.300l-1 1M14 10a4 4 0 0 0-5.700 0l-3 3A4 4 0 0 0 11 18.700l1-1"/>') };
const E = (s) => new Set(s.split(" "));
const K = { video: E("mp4 mov mkv m4v avi webm mxf mts m2ts wmv flv mpg mpeg 3gp"), audio: E("wav mp3 m4a aac flac aif aiff ogg opus wma caf"), image: E("jpg jpeg png webp gif svg avif bmp heic heif hif tif tiff psd cr2 cr3 nef arw dng raf orf rw2 pef srw raw"),
  pdf: E("pdf ai"), docx: E("docx docm dotx"), pptx: E("pptx pptm potx ppsx"), sheet: E("xlsx xls xlsm xlsb ods csv tsv"), doc: E("doc rtf odt wps key pages numbers ppt pps odp"), zip: E("zip rar 7z tar tgz gz bz2 xz cbz cbr"),
  text: E("txt md log json xml srt vtt ass html htm css js ts py sh bat ps1 ini cfg conf yaml yml toml sql c cpp h java swift go rs php rb tex cube edl fcpxml prproj ffmetadata csv") };
const NATIVE = E("jpg jpeg png webp gif svg avif bmp");
const ext = (n) => n.includes(".") ? n.split(".").pop().toLowerCase() : "";
const kind = (n) => { const e = ext(n); return Object.keys(K).find(k => K[k].has(e)) || "other"; };
const url = (f, what = "raw", more = "") => `/api/disks/${what}?d=${f.d}&p=${encodeURIComponent(f.p)}${more}`;
const libs = {};
const lib = (n) => libs[n] = libs[n] || new Promise((ok, no) => { const s = document.createElement("script"); s.src = "/static/lib/" + n; s.onload = ok; s.onerror = () => { delete libs[n]; no(new Error("Не загрузилась часть VG")); }; document.head.appendChild(s); });
const src = (n) => fetch("/static/lib/" + n).then(r => r.text());
VG.copyText = (t) => window.pywebview?.api?.copy ? window.pywebview.api.copy(t) : navigator.clipboard?.writeText(t);

let el = null, st = null, seq = 0;                                  // st = {f, list, stack, pl, z, zoom(), timer}
const $ = (s) => el.querySelector(s);
const fail = (t) => { $(".fv-b").innerHTML = `<div class="fv-no"><b>${esc(ext(st.f.name).toUpperCase() || "Файл")}</b><p>${esc(t)}</p>${st.f.d === "local" ? `<button class="btn primary" data-a="app">Открыть в программе</button>` : `<button class="btn primary" data-a="get">Скачать</button><button class="btn ghost" data-a="app">Открыть в программе</button>`}</div>`; };
const many = (n, a, b, c) => n + " " + (n % 10 === 1 && n % 100 !== 11 ? a : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? b : c);
const json = async (r) => { if (!r.ok) throw new Error(r.error || "Не получилось открыть"); return r; };
async function bytes(f, most = 120e6) {
  if (f.size > most) throw new Error("Файл слишком большой для просмотра");
  const r = await fetch(url(f)); if (!r.ok) throw new Error(await r.text() || "Файл не пришёл"); return r.arrayBuffer();
}

/* ---------- each kind ---------- */
const SHOW = {
  async video(f, b, my) {
    const s = await json(await api("/stream", { d: f.d, p: f.p })); if (my !== seq) return;
    const n = await api("/notes", { d: f.d, p: f.p }).catch(() => ({})); if (my !== seq) return;
    const v = document.createElement("video"), i = s.info, web = /^(mp4|m4v|mov|webm|mp3|m4a|aac|wav|flac|aiff?|ogg|opus)$/.test(ext(f.name)), mac = /Mac/.test(navigator.userAgent);
    const can = !i.vcodec ? web : web && (i.vcodec === "h264" && /^yuvj?420p$/.test(i.pix) || i.vcodec === "vp9" || mac && ["hevc", "prores"].includes(i.vcodec));
    b.classList.add("bare"); v.remove();
    st.pl = VGPlay(b, { hls: s.hls, raw: can ? s.raw : null, first: can && !s.far ? "raw" : "hls", info: i, title: f.name, notes: n.notes || [], pos: `${f.d}:${f.p}`, note: (x) => api("/notes", { d: f.d, p: f.p, ...x }) });
    if (f.d === "server") st.timer = setInterval(async () => { if (document.hidden) return; const r = await api("/notes", { d: f.d, p: f.p }).catch(() => null); if (my === seq && r?.ok) st.pl?.setNotes(r.notes); }, 12000);
  },
  audio(f, b, my) { return SHOW.video(f, b, my); },
  async image(f, b, my) {
    const e = ext(f.name), nat = NATIVE.has(e) && (f.d === "local" || f.size < 6e6 || e === "svg" || e === "gif"), big = nat ? url(f) : url(f, "pic", "&w=2400");
    b.innerHTML = `<div class="fv-im"><img class="lo" alt="" src="${e === "svg" ? "" : url(f, "pic", "&w=256")}"><img class="hi" alt=""></div>`;
    const im = b.firstChild, hi = im.lastChild, lo = im.firstChild; lo.onerror = () => lo.remove();
    await new Promise((ok, no) => { hi.onload = ok; hi.onerror = () => { if (hi.dataset.t) return no(new Error("Эту картинку VG пока не показывает")); hi.dataset.t = 1; hi.src = nat ? url(f, "pic", "&w=2400") : url(f); }; hi.src = big; });
    if (my !== seq) return; lo.remove(); hi.classList.add("on"); $(".fv-n").textContent = hi.naturalWidth > 1 ? `${hi.naturalWidth} × ${hi.naturalHeight}` : "";
    const fit = () => Math.min(1, im.clientWidth / hi.naturalWidth, im.clientHeight / hi.naturalHeight) || 1; let full = !nat || f.d === "local";
    st.zoom = (z, at) => {
      const k = z === 1 ? 0 : fit() * z, r = im.getBoundingClientRect(), x = at ? at.x - r.left : r.width / 2, y = at ? at.y - r.top : r.height / 2, w0 = hi.offsetWidth, px = (im.scrollLeft + x - hi.offsetLeft) / w0, py = (im.scrollTop + y - hi.offsetTop) / hi.offsetHeight;
      im.classList.toggle("in", !!k); hi.style.width = k ? hi.naturalWidth * k + "px" : ""; if (k) { im.scrollLeft = hi.offsetLeft + px * hi.offsetWidth - x; im.scrollTop = hi.offsetTop + py * hi.offsetHeight - y; if (!full && NATIVE.has(e)) { full = true; hi.src = url(f); } }
    };
    let d = null;
    im.onpointerdown = (ev) => { if (ev.button) return; d = { x: ev.clientX, y: ev.clientY, l: im.scrollLeft, t: im.scrollTop, m: false }; im.setPointerCapture(ev.pointerId); ev.preventDefault(); };
    im.onpointermove = (ev) => { if (!d) return; if (Math.hypot(ev.clientX - d.x, ev.clientY - d.y) > 4) d.m = true; im.scrollLeft = d.l - ev.clientX + d.x; im.scrollTop = d.t - ev.clientY + d.y; };
    im.onpointerup = (ev) => { const m = d?.m; d = null; if (m || ev.target !== hi && !im.classList.contains("in")) return; zoom(st.z > 1 ? 1 : Math.max(2, 1 / fit()), { x: ev.clientX, y: ev.clientY }); };
    im.addEventListener("wheel", (ev) => { if (!ev.ctrlKey && !ev.metaKey) return; ev.preventDefault(); zoom(st.z * (ev.deltaY < 0 ? 1.12 : .89), { x: ev.clientX, y: ev.clientY }); }, { passive: false });
  },
  async pdf(f, b, my, from) {
    const P = await import("/static/lib/pdf.min.js"); P.GlobalWorkerOptions.workerSrc = "/static/lib/pdf.worker.min.js";
    const task = P.getDocument({ url: from || url(f), disableAutoFetch: true, isEvalSupported: false }), doc = await task.promise.catch(e => { throw new Error(e?.name === "PasswordException" ? "Документ под паролем" : "PDF не открылся"); });
    if (my !== seq) return task.destroy(); st.off = () => task.destroy();
    const p1 = (await doc.getPage(1)).getViewport({ scale: 1 });
    b.innerHTML = `<div class="fv-sc"><div class="fv-pp"></div></div>`; const sc = b.firstChild, box = sc.firstChild, base = Math.min(p1.width > p1.height ? 1100 : 860, sc.clientWidth - 60), live = new Map(); let W = base;
    box.innerHTML = Array.from({ length: doc.numPages }, (_, n) => `<div class="fv-p" data-n="${n + 1}" style="width:${W}px;aspect-ratio:${p1.width}/${p1.height}"></div>`).join("");
    const draw = async (d) => {
      const n = +d.dataset.n, w = Math.round(W * Math.min(2, devicePixelRatio || 1)); if (live.get(n) === w) return; live.set(n, w);
      const pg = await doc.getPage(n), v0 = pg.getViewport({ scale: 1 }), v = pg.getViewport({ scale: Math.min(4000, w) / v0.width }); d.style.aspectRatio = `${v0.width}/${v0.height}`;
      const c = document.createElement("canvas"); c.width = v.width; c.height = v.height; await pg.render({ canvasContext: c.getContext("2d"), viewport: v, canvas: c }).promise.catch(() => {}); if (live.get(n) === w) d.replaceChildren(c);
    };
    const io = new IntersectionObserver(es => es.forEach(x => { if (x.isIntersecting) draw(x.target); else { live.delete(+x.target.dataset.n); x.target.replaceChildren(); } }), { root: sc, rootMargin: "900px" });
    box.querySelectorAll(".fv-p").forEach(x => io.observe(x));
    const count = () => { const mid = sc.getBoundingClientRect().top + sc.clientHeight / 2; let n = 1; for (const x of box.children) { if (x.getBoundingClientRect().top < mid) n = +x.dataset.n; else break; } $(".fv-n").textContent = `${n} / ${doc.numPages}`; };
    sc.addEventListener("scroll", () => requestAnimationFrame(() => my === seq && count()), { passive: true }); count();
    st.zoom = (z) => { const m = (sc.scrollTop + sc.clientHeight / 2) / sc.scrollHeight; W = base * z; box.querySelectorAll(".fv-p").forEach(x => { x.style.width = W + "px"; }); sc.scrollTop = m * sc.scrollHeight - sc.clientHeight / 2; clearTimeout(st.rz); st.rz = setTimeout(() => box.querySelectorAll(".fv-p canvas").forEach(c => draw(c.parentNode)), 200); };
  },
  async docx(f, b, my) { const [data, z, d] = await Promise.all([bytes(f), src("jszip.min.js"), src("docx-preview.min.js")]); if (my === seq) await frame(b, { kind: "docx", data, libs: [z, d] }); },
  async pptx(f, b, my) { const [data, mod] = await Promise.all([bytes(f, 300e6), src("pptx.min.js")]); if (my === seq) await frame(b, { kind: "pptx", data, mod }); },
  async doc(f, b, my) {
    const r = await json(await api(`/doc?d=${f.d}&p=${encodeURIComponent(f.p)}`)); if (my !== seq) return;
    if (r.html) return frame(b, { kind: "html", html: r.html }); if (r.pdf) return SHOW.pdf(f, b, my, r.pdf);
    b.innerHTML = `<div class="fv-sc"><div class="fv-pp"><img class="fv-one" alt="" src="${r.img}"><p>Здесь только первая страница. Целиком откроется в программе</p><button class="btn ghost" data-a="app">Открыть в программе</button></div></div>`;
  },
  async sheet(f, b, my) {
    await lib("xlsx.full.min.js"); const text = /^(csv|tsv)$/.test(ext(f.name)); let wb;
    try { wb = text ? XLSX.read((await json(await api(`/text?d=${f.d}&p=${encodeURIComponent(f.p)}`))).text, { type: "string", cellDates: true, raw: true }) : XLSX.read(await bytes(f, 60e6), { cellDates: true, sheetRows: 20000 }); } catch (e) { throw new Error(/password/i.test(e.message) ? "Таблица под паролем" : e.message.length < 60 && /[а-я]/i.test(e.message) ? e.message : "Таблица не открылась"); }
    if (my !== seq) return;
    b.innerHTML = `<div class="fv-sc fv-xl"><table></table></div><div class="fv-tabs">${wb.SheetNames.map((n, k) => `<button data-s="${k}">${esc(n)}</button>`).join("")}</div>`;
    const sc = b.firstChild, t = sc.firstChild, L = (n) => { let s = ""; for (n++; n; n = Math.floor((n - 1) / 26)) s = String.fromCharCode(65 + (n - 1) % 26) + s; return s; }; let more = null;
    const sheet = (k) => {
      b.querySelectorAll(".fv-tabs button").forEach((x, n) => x.classList.toggle("on", n === k)); const w = wb.Sheets[wb.SheetNames[k]], R = w["!ref"] ? XLSX.utils.decode_range(w["!ref"]) : { s: { r: 0, c: 0 }, e: { r: 0, c: 0 } }, C = Math.min(R.e.c, 200), span = {}, skip = new Set();
      for (const m of (w["!merges"] || []).slice(0, 4000)) { span[m.s.r + "," + m.s.c] = [m.e.r - m.s.r + 1, m.e.c - m.s.c + 1]; if ((m.e.r - m.s.r + 1) * (m.e.c - m.s.c + 1) < 4000) for (let r = m.s.r; r <= m.e.r; r++) for (let c = m.s.c; c <= m.e.c; c++) if (r !== m.s.r || c !== m.s.c) skip.add(r + "," + c); }
      const cols = w["!cols"] || []; t.innerHTML = `<colgroup><col style="width:46px">${Array.from({ length: C + 1 }, (_, c) => `<col style="width:${cols[c]?.hidden ? 0 : Math.max(40, Math.min(420, cols[c]?.wpx || 96))}px">`).join("")}</colgroup><thead><tr><th></th>${Array.from({ length: C + 1 }, (_, c) => `<th>${L(c)}</th>`).join("")}</tr></thead><tbody></tbody>`;
      const body = t.lastChild; let r = 0;
      more = () => { let h = ""; const to = Math.min(R.e.r + 1, r + 200); for (; r < to; r++) { h += `<tr><th>${r + 1}</th>`; for (let c = 0; c <= C; c++) { const id = r + "," + c; if (skip.has(id)) continue; const x = w[XLSX.utils.encode_cell({ r, c })], s = span[id]; h += `<td${s ? ` rowspan="${s[0]}" colspan="${s[1]}"` : ""}${x?.t === "n" ? ' class="num"' : ""}>${x ? esc(x.v === undefined && x.f ? "=" + x.f : x.w ?? (x.v instanceof Date ? x.v.toLocaleDateString("ru-RU") : x.v ?? "")) : ""}</td>`; } h += "</tr>"; } body.insertAdjacentHTML("beforeend", h); if (r > R.e.r) more = null; };
      more(); sc.scrollTop = 0; $(".fv-n").textContent = many(R.e.r + 1, "строка", "строки", "строк");
    };
    sc.addEventListener("scroll", () => { while (more && sc.scrollTop + sc.clientHeight > sc.scrollHeight - 800) more(); }, { passive: true });
    b.querySelector(".fv-tabs").onclick = (e) => e.target.dataset.s && sheet(+e.target.dataset.s); st.zoom = (z) => { t.style.zoom = z; }; sheet(0);
  },
  async text(f, b, my) { const r = await json(await api(`/text?d=${f.d}&p=${encodeURIComponent(f.p)}`)); if (my !== seq) return; b.innerHTML = `<div class="fv-sc"><pre class="fv-tx"></pre></div>`; const p = b.querySelector("pre"); p.textContent = r.text + (r.cut ? "\n\n… дальше файл не показан, он очень большой" : ""); st.zoom = (z) => { p.style.fontSize = 14.500 * z + "px"; }; },
  async zip(f, b, my) {
    const r = await json(await api("/archive", { d: f.d, p: f.p })); if (my !== seq) return; let at = ""; const files = r.items.filter(x => !x.dir);
    $(".fv-n").textContent = many(files.length, "файл", "файла", "файлов") + ` · ${fmtSize(files.reduce((s, x) => s + x.size, 0)) || "0 КБ"}`;
    const draw = () => {
      const dirs = new Set(), rows = [];
      for (const x of r.items) { if (!x.name.startsWith(at)) continue; const rest = x.name.slice(at.length), k = rest.indexOf("/"); if (k > 0) dirs.add(rest.slice(0, k)); else if (x.dir) dirs.add(rest); else if (rest) rows.push(x); }
      b.innerHTML = `<div class="fv-sc"><div class="fv-ar"><div class="fv-ah"><button data-up title="Назад"${at ? "" : " disabled"}>${IC.left}</button><b>${esc(at ? at.slice(0, -1).split("/").join(" / ") : f.name)}</b><button class="btn primary" data-a="unpack">Распаковать</button></div>`
        + [...dirs].filter(Boolean).sort((x, y) => x.localeCompare(y, "ru", { numeric: true })).map(d => `<div class="fv-r" data-dir="${esc(d)}">${VG.dkIcon({ dir: true, name: d })}<span>${esc(d)}</span></div>`).join("") + rows.map(x => `<div class="fv-r" data-n="${x.n}">${VG.dkIcon({ name: x.name })}<span>${esc(x.name.slice(at.length))}</span><small>${x.lock ? "под паролем" : fmtSize(x.size)}</small></div>`).join("") + `</div></div>`;
    };
    draw();
    b.onclick = async (e) => {
      if (e.target.closest("[data-up]")) { at = at.slice(0, -1).includes("/") ? at.slice(0, at.slice(0, -1).lastIndexOf("/") + 1) : ""; return draw(); }
      const w = e.target.closest(".fv-r"); if (!w) return; if (w.dataset.dir !== undefined) { at += w.dataset.dir + "/"; return draw(); }
      const x = r.items.find(y => y.n === +w.dataset.n); w.classList.add("busy"); const t = await api("/archive/take", { d: f.d, p: f.p, n: x.n, name: x.name }).catch(() => ({})); w.classList.remove("busy"); if (my !== seq) return;
      if (!t.ok) return toast(t.error || "Не получилось достать файл"); open({ d: t.d, p: t.p, size: t.size, name: x.name.split("/").pop() }, { stack: [...st.stack, { f, list: st.list }] });
    };
  },
  other() { throw new Error("Этот вид файла VG пока не показывает"); },
};

/* a closed frame: its own empty origin, no network; it gets the bytes and draws */
const FRAME = `<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline' blob:; style-src 'unsafe-inline' blob:; img-src data: blob:; font-src data: blob:; media-src data: blob:; connect-src blob: data:; worker-src blob:">
<style>html{background:#0f0f0f}body{margin:0;padding:26px 0 60px;font:16px/1.6 -apple-system,"Segoe UI",sans-serif;color:#1d1d1f}::-webkit-scrollbar{width:10px;height:10px}::-webkit-scrollbar-thumb{background:#333;border-radius:8px}
.docx-wrapper{background:none!important;padding:0!important}.docx-wrapper>section.docx{margin:0 auto 22px!important;box-shadow:0 10px 40px rgba(0,0,0,.45)!important;border-radius:4px}.paper{max-width:760px;margin:0 auto;padding:56px 64px;background:#fff;border-radius:4px;overflow-wrap:anywhere}.paper img{max-width:100%}
.slides{width:min(1120px,calc(100vw - 80px));margin:0 auto}</style><body><div id="r"></div><script>
const r=document.getElementById("r"),blob=s=>URL.createObjectURL(new Blob([s],{type:"text/javascript"}));
addEventListener("message",async e=>{if(e.source!==parent)return;const m=e.data;if(m.z){document.body.style.zoom=m.z;return}try{
for(const s of m.libs||[])await new Promise((ok,no)=>{const x=document.createElement("script");x.src=blob(s);x.onload=ok;x.onerror=no;document.head.append(x)});
if(m.kind==="docx")await docx.renderAsync(m.data,r,null,{inWrapper:true,ignoreLastRenderedPageBreak:false,useBase64URL:true});
else if(m.kind==="pptx"){r.className="slides";const M=await import(blob(m.mod));const v=await M.PptxViewer.open(m.data,r,{zipLimits:M.RECOMMENDED_ZIP_LIMITS,lazySlides:true,lazyMedia:true,pdfjs:false,listOptions:{windowed:true,initialSlides:4,batchSize:4}});parent.postMessage({n:v.slideCount||(v.presentationData&&v.presentationData.slides.length)||0},"*")}
else{r.className="paper";r.innerHTML=m.html}parent.postMessage({ok:1},"*")}catch(x){parent.postMessage({err:String(x&&x.message||x)},"*")}});
addEventListener("keydown",e=>{if(["Escape","ArrowLeft","ArrowRight"].includes(e.key)||((e.metaKey||e.ctrlKey)&&"+-=".includes(e.key))){e.preventDefault();parent.postMessage({key:e.key},"*")}});addEventListener("click",e=>{const a=e.target.closest&&e.target.closest("a");if(a){e.preventDefault();const h=a.getAttribute("href")||"";if(h[0]==="#"){const t=document.getElementById(h.slice(1));t&&t.scrollIntoView()}else parent.postMessage({href:h},"*")}});parent.postMessage({ready:1},"*")<\/script>`;
function frame(b, msg) {
  return new Promise((ok, no) => {
    b.innerHTML = `<iframe class="fv-f" sandbox="allow-scripts"></iframe><div class="fv-w"><div class="spin"></div></div>`; const fr = b.firstChild, my = seq;
    const on = (e) => {
      if (e.source !== fr.contentWindow) return; if (my !== seq) return window.removeEventListener("message", on); const m = e.data || {};
      if (m.ready) fr.contentWindow.postMessage(msg, "*"); else if (m.ok) { b.querySelector(".fv-w")?.remove(); fr.focus(); ok(); } else if (m.err) { console.warn("[fileview]", m.err); no(new Error("Документ не открылся")); }
      else if (m.n) $(".fv-n").textContent = many(m.n, "слайд", "слайда", "слайдов"); else if (m.key) key({ key: m.key, metaKey: "+-=".includes(m.key), preventDefault() {}, stopPropagation() {} }); else if (/^https?:\/\//.test(m.href || "") && confirm("Открыть ссылку из документа?\n\n" + m.href)) VG.api("/api/open-url", { url: m.href });
    };
    window.addEventListener("message", on); st.off = () => window.removeEventListener("message", on); st.zoom = (z) => fr.contentWindow?.postMessage({ z }, "*"); fr.srcdoc = FRAME;
  });
}

/* ---------- the window ---------- */
function zoom(z, at) { if (!st?.zoom) return; st.z = Math.max(st.k === "image" ? 1 : .5, Math.min(st.k === "image" ? 12 : 3, z)); st.zoom(st.z, at); $(".fv-z").textContent = Math.round(st.z * 100) + "%"; }
function drop() { if (!st) return; clearInterval(st.timer); st.off?.(); st.pl?.destroy(); st.pl = null; pop(); }
function close() { if (!el) return; seq++; drop(); const e = el; el = st = null; document.removeEventListener("keydown", key, true); e.classList.remove("open"); setTimeout(() => e.remove(), 200); }
function key(e) {
  if (!el || document.querySelector("#feedback.open, .modal:not(.hidden)")) return;
  if (st.pl?.key(e)) return e.stopPropagation();
  if (/INPUT|TEXTAREA/.test(e.target?.tagName || "")) return;
  if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); if (el.querySelector(".fv-pop")) pop(); else back() || close(); }
  else if ((e.metaKey || e.ctrlKey) && /^[+=-]$/.test(e.key)) { e.preventDefault(); e.stopPropagation(); zoom(st.z * (e.key === "-" ? .85 : 1.18)); }
  else if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); e.stopPropagation(); step(e.key === "ArrowLeft" ? -1 : 1); }
  else if (e.key === " " && !st.pl) { e.preventDefault(); e.stopPropagation(); close(); } else e.stopPropagation();
}
const back = () => { const p = st.stack?.pop(); if (p) open(p.f, { list: p.list, stack: st.stack }); return !!p; };
function step(k) { const L = st.list || [], n = L.findIndex(x => x.p === st.f.p); if (n >= 0 && L[n + k]) open(L[n + k], { list: L, stack: st.stack }); }
async function open(f, o = {}) {
  const my = ++seq, first = !el; drop();
  if (first) { el = document.createElement("div"); el.className = "fv"; document.body.appendChild(el); requestAnimationFrame(() => el?.classList.add("open")); document.addEventListener("keydown", key, true); el.addEventListener("click", click); }
  const k = kind(f.name), L = o.list || [], n = L.findIndex(x => x.p === f.p); st = { f, k, list: L, stack: o.stack || [], z: 1 };
  const zm = ["image", "pdf", "docx", "pptx", "doc", "sheet", "text"].includes(k);
  el.innerHTML = `<div class="fv-win ${k}"><div class="fv-t">${st.stack.length ? `<button data-a="back" title="Назад в архив">${IC.left}</button>` : ""}<b title="${esc(f.p)}">${esc(f.name)}</b><span class="fv-n"></span><i></i>${zm ? `<button data-a="out" title="Меньше">${IC.minus}</button><span class="fv-z">100%</span><button data-a="in" title="Больше">${IC.plus}</button>` : ""}
    ${k === "video" || k === "audio" ? `<button class="tx" data-a="share" title="Клиент смотрит в браузере и пишет комментарии">${IC.link}Ссылка клиенту</button>` : ""}${f.d !== "local" ? `<button data-a="get" title="Скачать на компьютер">${IC.down}</button>` : ""}<button data-a="app" title="Открыть в программе">${IC.app}</button><button data-a="close" title="Закрыть  Esc">${IC.x}</button></div>
    <div class="fv-b"><div class="fv-w"><div class="spin"></div></div></div></div>${n > 0 ? `<button class="fv-go l" data-a="prev">${IC.left}</button>` : ""}${n >= 0 && n < L.length - 1 ? `<button class="fv-go r" data-a="next">${IC.right}</button>` : ""}`;
  try { await SHOW[k](f, $(".fv-b"), my); } catch (e) { if (my === seq) { st.zoom = null; fail(/[а-я]/i.test(e.message) ? e.message : "Не получилось открыть"); if (!/[а-я]/i.test(e.message)) console.warn("[fileview]", e); } }
}
const pop = () => el?.querySelector(".fv-pop")?.remove();
async function click(e) {
  if (e.target === el) return close();
  const b = e.target.closest("[data-a]"); if (!b) { if (!e.target.closest(".fv-pop")) pop(); return; } const a = b.dataset.a, f = st.f;
  if (b.closest(".vp")) return;
  if (a === "close") close(); else if (a === "back") back(); else if (a === "in") zoom(st.z * 1.25); else if (a === "out") zoom(st.z / 1.25); else if (a === "prev") step(-1); else if (a === "next") step(1);
  else if (a === "get") { const dir = await VG.dkWhere(); if (dir === null) return; const r = await api("/download", { d: f.d, paths: [f.p], dir }); toast(r.ok ? `Скачиваю в «${VG.dkFolder(dir)}»` : r.error); VG.modes.dk?.poll?.(); }
  else if (a === "app") { if (f.d !== "local") toast("Открываю…"); const r = await api("/open", { d: f.d, p: f.p }); if (!r.ok) toast(r.error); }
  else if (a === "unpack") { b.disabled = true; b.textContent = "Распаковываю…"; const r = await api("/unpack", { d: f.d, p: f.p }).catch(() => ({})); if (!r.ok) { b.disabled = false; b.textContent = "Распаковать"; return toast(r.error || "Не получилось распаковать"); } toast(r.job ? "Распаковал, загружаю папку на диск" : "Готово: папка рядом с архивом"); close(); VG.modes.dk?.poll?.(); VG.modes.dk?.reload?.(); }
  else if (a === "share") share(b);
}

/* ---------- the client's link ---------- */
async function share(b) {
  if (el.querySelector(".fv-pop")) return pop();
  const my = seq, f = st.f, box = document.createElement("div"); box.className = "fv-pop"; box.innerHTML = `<div class="spin"></div>`; $(".fv-win").appendChild(box);
  const ask = async (more) => { const r = await api("/share", { d: f.d, p: f.p, ...more }).catch(() => ({ error: "Нет связи с сервером" })); return my === seq && box.isConnected ? r : null; };
  let r = await ask(); if (!r) return;
  if (r.job) {
    VG.modes.dk?.poll?.();
    while (r.job) {
      const j = (await api("/jobs").catch(() => ({}))).jobs?.find(j => j.id === r.job); if (my !== seq || !box.isConnected) return;
      if (j?.state === "error") { r = { error: j.error }; break; }
      box.innerHTML = `<b>Копирую на сервер</b><p>Ссылка появится, когда видео будет там${j?.total ? ": " + Math.floor(j.done / j.total * 100) + "%" : ""}</p>`;
      if (!j || j.state === "done") { r = await ask(); if (!r) return; if (r.job && !j) { r = { error: "Видео не скопировалось" }; } } else await new Promise(ok => setTimeout(ok, 1000));
    }
  }
  if (!r.ok) { box.innerHTML = `<p>${esc(r.error || "Не получилось")}</p>`; return; }
  box.innerHTML = `<b>Ссылка для клиента</b><p>Открывается в любом браузере, без входа. Клиент видит только это видео и пишет комментарии на нужной секунде</p><div class="fv-lk"><input readonly value="${esc(r.link)}"><button class="btn primary">Скопировать</button></div><label class="tg-row"><input type="checkbox"${r.dl ? " checked" : ""}><span>Разрешить скачать оригинал</span></label><button class="fv-off">Закрыть доступ</button>`;
  const c = box.querySelector(".btn"); c.onclick = () => { VG.copyText(r.link); c.textContent = "Скопировано"; }; box.querySelector(".fv-lk input").onclick = (e) => e.target.select();
  box.querySelector("[type=checkbox]").onchange = (e) => ask({ dl: e.target.checked }); box.querySelector(".fv-off").onclick = async () => { await api("/share", { op: "close", id: r.id }); pop(); toast("Ссылка больше не работает"); };
}
VG.fview = { open, close, kind, get on() { return !!el; } };
})();
