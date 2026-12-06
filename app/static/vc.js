/* VC — Voice Cleaner: drop audio / video -> clean "podcast ready" voice. Queue with overall %, per-file rows,
   presets (Подкаст = automatic per file · Пользовательский = sliders), A/B preview player. */
(() => {
const $ = (id) => document.getElementById("vc-" + id);
const api = (p, b) => VG.api("/vc" + p, b);
const { esc, toast } = VG;
const SL = [
  ["noise", "Шум", "фон, гул улицы, кондиционер, шипение — нейросеть DeepFilterNet3"],
  ["reverb", "Эхо комнаты", "реверберация / «бочка» — нейросеть Mel-RoFormer de-reverb"],
  ["breaths", "Вздохи и фон", "приглушает вздохи и тихие посторонние голоса между фразами"],
  ["tech", "Техно-шумы", "гул 50/60 Гц с гармониками, щелчки, клики во рту"],
  ["level", "Выравнивание", "тихие и громкие фразы — к одной громкости (лёгкий компрессор)"],
  ["peaks", "Де-пик", "резкие пики и выкрики, лимитер"],
  ["deess", "Де-эссер", "свистящие «с», «ш», «щ»"],
  ["depth", "Глубина", "тело и «близость» голоса: полка 100–200 Гц (под высоту голоса) + убирает «картон» ~300 Гц"],
  ["clarity", "Чёткость", "разборчивость 2–5 кГц и «воздух» 10–12 кГц"],
  ["density", "Плотность", "радио-звучание: мягкая параллельная компрессия и лёгкая сатурация"],
  ["strength", "Общая сила", "масштаб всех ручек: 50% — вдвое мягче"],
];
const ST = { new: "Новый", analyzing: "Слушаю…", ready: "Готов", queued: "В очереди", running: "Чищу", done: "Готово", error: "Ошибка", stopped: "Остановлен" };
let S = { items: [], settings: {} }, open = new Set(), sel = null, lastKey = "", timer = null, saveT = 0;

const fmt = (s) => VG.fmtClock(s);
function pct(x) { return Math.floor((x || 0) * 100) + "%"; }

/* ---------------- settings & sliders ---------------- */
const autoKey = () => { const s = S.settings || {}; return `${s.preset === "podcast" ? "podcast" : "natural"}:${s.engine || "dfn3"}:${s.force ? 1 : 0}`; };
function renderEngine() {
  const s = S.settings || {}, E = S.engines || {}, eng = s.engine || "dfn3";
  document.querySelectorAll("#vc-engine button").forEach(b => b.classList.toggle("on", b.dataset.e === eng));
  $("optForce").checked = !!s.force;
  const e = E[eng] || {}, other = E[eng === "dfn3" ? "inworld" : "dfn3"] || {};
  const speed = (x) => x && x.rtf ? `последний прогон ×${x.rtf} от реального времени${x.device ? " · " + x.device : ""}` : "ещё не запускали";
  let t;
  if (e.ok === false) t = eng === "inworld" ? "Inworld не установлен — запусти ~/VG/install_vc.sh" : "DeepFilterNet3 не установлен — запусти ~/VG/install_vc.sh";
  else t = (eng === "inworld" ? "Inworld Voice Isolator v1 · 64M · 48 кГц · режет фон, не трогает голос · " : "DeepFilterNet3 · 48 кГц · ") + speed(e);
  if (eng === "inworld" && e.device === "cpu") t += " · ⚠ без Metal — на процессоре в десятки раз медленнее";
  $("engNote").textContent = t;
  $("engNote").classList.toggle("warn", e.ok === false);
}
function curParams() {
  const s = S.settings || {};
  if (s.preset === "custom") return { ...s.custom };
  const it = S.items.find(i => i.id === sel) || S.items.find(i => i.analysis);
  if (it && it.analysis) {
    const v = (it.analysis.autos || {})[autoKey()];
    const auto = v ? v.p : (s.preset === "podcast" ? (it.analysis.auto_podcast || it.analysis.auto) : it.analysis.auto);
    return { ...auto, strength: 100 };
  }
  return { ...(s.custom || {}) };
}
function renderPanel() {
  renderEngine();
  const s = S.settings || {}, p = curParams(), auto = s.preset !== "custom";
  document.querySelectorAll("#vc-preset button").forEach(b => b.classList.toggle("on", b.dataset.p === s.preset));
  $("panel").classList.toggle("open", !!s.panel || s.preset === "custom");
  $("panelBtn").classList.toggle("on", !!s.panel || s.preset === "custom");
  $("panel").classList.toggle("auto", auto);
  const g = $("sliders");
  if (!g.children.length) {
    g.innerHTML = SL.map(([k, l, h]) => (k === "noise" ? '<div class="grp">Очистка</div>' : k === "depth" ? '<div class="grp">Улучшение голоса · «радио»</div>' : k === "strength" ? '<div class="grp"></div>' : "") +
      `<label class="sl" data-k="${k}" title="${esc(h)}"><span class="l">${l}</span>
      <input type="range" min="0" max="100" step="1" data-k="${k}"><b class="v"></b></label>`).join("");
    g.querySelectorAll("input").forEach(inp => inp.addEventListener("input", onSlide));
  }
  g.querySelectorAll("input").forEach(inp => {
    if (document.activeElement === inp) return;
    const v = Math.round(p[inp.dataset.k] ?? 0); inp.value = v;
    inp.style.setProperty("--p", v + "%");
    inp.parentElement.querySelector(".v").textContent = v + "%";
  });
  const it = S.items.find(i => i.id === sel) || S.items.find(i => i.analysis);
  $("panelNote").textContent = auto ? (it ? `Авто для «${it.name}» — пресет «${s.preset === "podcast" ? "Подкаст" : "Натуральный"}». Сдвинешь ручку — станет «Пользовательский».`
    : "Авто: VC послушает каждый файл и сам выставит ручки") : "Эти ручки применяются ко всем файлам очереди";
  const L = $("lufs");
  if (!L.options.length) L.innerHTML = (S.lufs_choices || [-14, -16, -19, -23]).map(v => `<option value="${v}">${v} LUFS${v === -16 ? " · подкаст" : v === -14 ? " · YouTube/Spotify" : v === -19 ? " · моно-подкаст" : " · ТВ (EBU R128)"}</option>`).join("");
  L.value = String(s.lufs ?? -16);
  $("optVideo").checked = s.video !== false;
  $("outTxt").textContent = s.out_mode === "folder" && s.out_dir ? s.out_dir.replace(/^\/Users\/[^/]+/, "~") : "рядом с исходником · «VG VC дата»";
}
function onSlide(e) {
  const inp = e.target, v = +inp.value;
  inp.style.setProperty("--p", v + "%"); inp.parentElement.querySelector(".v").textContent = v + "%";
  const s = S.settings;
  if (s.preset !== "custom") {                // moving a knob in «Подкаст» -> custom, starting from the auto values
    s.custom = { ...curParams() }; s.preset = "custom";
  }
  s.custom[inp.dataset.k] = v;
  clearTimeout(saveT);
  saveT = setTimeout(async () => { await api("/api/settings", { preset: "custom", custom: s.custom }); renderPanel(); P.slidersChanged(); }, 350);
}
async function saveSettings(patch) { const r = await api("/api/settings", patch); if (r.settings) S.settings = r.settings; renderPanel(); }

/* ---------------- queue ---------------- */
async function addPaths(paths) {
  if (!paths || !paths.length) return;
  const r = await api("/api/add", { paths });
  if (r.skipped && r.skipped.length) toast("Уже в очереди или это результат VC: " + r.skipped.slice(0, 3).join(", "));
  if (r.added && r.added.length) { toast(r.added.length > 1 ? `Добавлено файлов: ${r.added.length}` : "Добавил — слушаю запись"); sel = sel || r.added[0]; }
  else if (!r.skipped?.length) toast("Это не аудио и не видео");
  apply(r);
}
function rowHtml(i) {
  const isOpen = open.has(i.id), a = i.analysis;
  const p = i.status === "done" ? 1 : i.progress || 0;
  let right = "";
  if (i.status === "running") right = `${pct(p)} · ${fmt(i.elapsed)}${i.eta != null ? " · осталось " + fmt(i.eta) : ""}`;
  else if (i.status === "analyzing") right = pct(p);
  else if (i.status === "done") right = `за ${fmt(i.elapsed)}`;
  const chip = `<span class="chip ${i.status}">${ST[i.status] || i.status}</span>`;
  const meta = [fmt(i.dur), i.kind === "video" ? "видео" : "аудио", i.sr ? (i.sr / 1000).toString().replace(".", ",") + " кГц" : "", i.ch === 1 ? "моно" : i.ch === 2 ? "стерео" : i.ch ? i.ch + " кан." : ""].filter(Boolean).join(" · ");
  let body = "";
  if (isOpen) {
    const av = a && (a.autos || {})[autoKey()];
    const rs = av ? av.why : ((S.settings || {}).preset === "podcast" ? (a.reasons_podcast || a.reasons) : (a && a.reasons));
    const reasons = a ? `<div class="why"><div class="h">Что решил VC</div><ul>${(rs || []).map(r => `<li>${esc(r)}</li>`).join("")}</ul></div>` : "";
    const used = i.params ? `<div class="used">Ручки: ${SL.map(([k, l]) => `${l.toLowerCase()} ${Math.round(i.params[k] ?? 0)}%`).join(" · ")} · ${i.params.lufs} LUFS · модель: ${i.params.engine === "inworld" ? "Inworld" : "DeepFilterNet3"}</div>` : "";
    const res = i.result ? `<div class="used">Громкость ${i.result.lufs_out} LUFS · нейросети: ${(i.result.neural || []).join(" + ") || "—"}${i.result.device ? " (" + i.result.device + ")" : ""} · ${i.result.wall ? "скорость ×" + Math.round((i.dur || 0) / i.result.wall) + " от реального времени" : ""}</div>` : "";
    const outs = [i.out, i.out_video].filter(Boolean).map(o => `<button class="outp" data-a="reveal" data-id="${i.id}" title="Показать в Finder">${VG.icon.finder}<span>${esc(o.replace(/^\/Users\/[^/]+/, "~"))}</span></button>`).join("");
    body = `<div class="body">${reasons}${used}${res}${outs}${i.error ? `<div class="err">${esc(i.error)}</div>` : ""}
      <div class="ra"><button class="btn" data-a="listen" data-id="${i.id}"${a ? "" : " disabled"}>🎧 Послушать до / после</button>
      ${i.status !== "running" ? `<button class="btn ghost" data-a="reanalyze" data-id="${i.id}">Переслушать</button><button class="btn ghost" data-a="remove" data-id="${i.id}">Убрать</button>` : ""}</div></div>`;
  }
  return `<div class="row ${i.status}${isOpen ? " open" : ""}${i.id === sel ? " sel" : ""}" data-id="${i.id}">
    <div class="rh" data-a="toggle" data-id="${i.id}"><i class="chev"></i><div class="nm"><b>${esc(i.name)}</b><small>${esc(meta)}</small></div>
      ${chip}<span class="rt">${right}</span>
      <button class="ic" data-a="listen" data-id="${i.id}" title="Послушать до / после"${a ? "" : " disabled"}><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 15v-3a8 8 0 0 1 16 0v3"/><rect x="3" y="14" width="4" height="6" rx="1.5"/><rect x="17" y="14" width="4" height="6" rx="1.5"/></svg></button>
    </div>
    <div class="bar thin"><i style="width:${(p * 100).toFixed(1)}%"></i></div>${body}</div>`;
}
function renderList() {
  const box = $("list");
  const key = JSON.stringify(S.items.map(i => [i.id, i.status, !!i.analysis, i.error, i.out, i.out_video, i.stage])) + [...open].join() + sel + autoKey();
  if (key === lastKey) {
    S.items.forEach(i => {
      const el = box.querySelector(`.row[data-id="${i.id}"]`); if (!el) return;
      const p = i.status === "done" ? 1 : i.progress || 0;
      el.querySelector(".bar > i").style.width = (p * 100).toFixed(1) + "%";
      const rt = el.querySelector(".rt");
      if (i.status === "running") rt.textContent = `${pct(p)} · ${fmt(i.elapsed)}${i.eta != null ? " · осталось " + fmt(i.eta) : ""}`;
      else if (i.status === "analyzing") rt.textContent = pct(p);
    });
  } else {
    lastKey = key;
    box.innerHTML = S.items.map(rowHtml).join("");
  }
  $("empty").classList.toggle("hidden", S.items.length > 0);
  $("clear").classList.toggle("hidden", !S.items.some(i => i.status === "done"));
}
function renderOverall() {
  const o = S.overall || {}, run = S.running;
  const btn = $("run");
  btn.classList.toggle("stop", run);
  btn.title = run ? "Стоп" : S.resumable ? "Продолжить" : "Запустить";
  btn.innerHTML = run ? '<svg viewBox="0 0 24 24"><rect x="6.5" y="6.5" width="11" height="11" rx="2" fill="currentColor"/></svg>'
    : '<svg viewBox="0 0 24 24"><path d="M8 5.5v13l11-6.5z" fill="currentColor"/></svg>';
  const todo = S.items.filter(i => ["ready", "new", "analyzing", "stopped", "queued", "error"].includes(i.status)).length;
  let txt;
  if (S.wait) txt = `Жду конца рендера (${S.wait}) — чтобы не тормозить его`;
  else if (run) { const cur = S.items.find(i => i.status === "running"); txt = cur ? `Чищу «${cur.name}» · ${o.n_done}/${o.n}` : "Готовлю…"; }
  else if (S.error) txt = S.error;
  else if (o.n && o.n_done === o.n) txt = `Готово: ${o.n_done} из ${o.n}`;
  else if (S.resumable) txt = "Остановлено — ▶ продолжит с того же файла";
  else txt = todo ? `Готово к запуску: ${todo} ${todo === 1 ? "файл" : todo < 5 ? "файла" : "файлов"} · пресет «${S.settings.preset === "custom" ? "Пользовательский" : S.settings.preset === "podcast" ? "Подкаст" : "Натуральный"}»` : "Перетащи файлы и нажми ▶";
  $("ovText").textContent = txt;
  $("ovText").classList.toggle("err", !!S.error && !run);
  $("ovPct").textContent = (run || o.n_done) ? pct(o.pct) : "";
  $("ovBar").style.width = ((o.pct || 0) * 100).toFixed(1) + "%";
  $("ovSub").textContent = run && o.eta != null ? `осталось ≈ ${fmt(o.eta)} · всего звука ${fmt(o.total_s)}` : (o.total_s ? `всего звука ${fmt(o.total_s)}` : "");
  $("inst").classList.toggle("hidden", S.installed !== false);
}
function apply(r) {
  if (!r || r.ok === false) return;
  S = { ...S, ...r };
  if (sel && !S.items.find(i => i.id === sel)) sel = null;
  renderOverall(); renderList(); renderPanel();
}
async function poll() { try { apply(await api("/api/state")); } catch {} }

async function run(extra) {
  if (S.running) { await api("/api/stop", {}); toast("Останавливаю…"); return poll(); }
  const r = await api("/api/run", extra || {});
  if (r.need === "render") return askRender(r);
  if (r.ok === false) { toast(r.error); return; }
  apply(r);
}
function askRender(r) {
  const d = $("ask"); d.classList.remove("hidden");
  $("askTxt").textContent = r.error;
  $("askWait").onclick = () => { d.classList.add("hidden"); run({ wait: true }); };
  $("askGo").onclick = () => { d.classList.add("hidden"); run({ allow_render: true }); };
  $("askNo").onclick = () => d.classList.add("hidden");
}

/* ---------------- preview player (A/B) ---------------- */
const P = {
  it: null, wave: [], dur: 0, pos: 0, playing: false, mode: "B", ctx: null, buf: null, win: null, srcs: [], gains: null,
  t0ctx: 0, pos0: 0, el: null, job: null, reqT: 0, raf: 0, pending: null,
  async open(id) {
    const it = S.items.find(i => i.id === id); if (!it || !it.analysis) return;
    this.stop(); this.it = it; sel = id; this.dur = it.dur || it.analysis.dur || 0; this.pos = Math.min(this.dur * 0.3, 60);
    this.buf = null; this.win = null;
    $("player").classList.remove("hidden"); document.getElementById("view-vc").classList.add("with-player");
    $("pName").textContent = it.name;
    const w = await api(`/api/item/${id}/wave`); this.wave = w.wave || [];
    this.el = this.el || new Audio(); this.el.src = `/vc/src/${id}`; this.el.preload = "auto";
    this.draw(); this.setMode(this.mode); this.request(this.pos); renderPanel(); renderList();
  },
  close() { this.stop(); this.it = null; $("player").classList.add("hidden"); document.getElementById("view-vc").classList.remove("with-player"); },
  ensureCtx() {
    if (!this.ctx) { this.ctx = new (window.AudioContext || window.webkitAudioContext)(); }
    if (this.ctx.state === "suspended") this.ctx.resume();
    return this.ctx;
  },
  inWin(t) { return this.win && this.buf && t >= this.win.t0 && t < this.win.t0 + this.win.dur - 0.15; },
  async request(t) {
    if (!this.it) return;
    const id = this.it.id, params = S.settings.preset === "custom" ? S.settings.custom : null, my = ++this.reqT;
    this.status("Готовлю обработку 25 с вокруг этого места…", true);
    const r = await api("/api/preview", { id, t, params });
    if (my !== this.reqT) return;
    if (!r.ok) { this.status(r.error || "Не получилось", false, true); return; }
    let st = r;
    while (st.state === "running") {
      await new Promise(res => setTimeout(res, 300));
      if (my !== this.reqT) return;
      st = await api(`/api/preview/${r.job}`);
      if (st.state === "running") this.status(`Готовлю обработку… ${pct(st.p)}`, true);
    }
    if (st.state !== "done") { if (st.state !== "cancelled") this.status(st.error || "Не получилось", false, true); return; }
    const ctx = this.ensureCtx();
    const [a, b] = await Promise.all([st.orig, st.proc].map(u => fetch(u + "?t=" + Date.now()).then(x => x.arrayBuffer()).then(x => ctx.decodeAudioData(x))));
    if (my !== this.reqT) return;
    const wasPlaying = this.playing, cur = this.now();
    this.buf = { A: a, B: b }; this.win = { t0: st.t0, dur: st.dur };
    this.status(`Готово: ${fmt(st.t0)}–${fmt(st.t0 + st.dur)} · громкость оригинала выровнена для честного сравнения`);
    if (wasPlaying) { this.stopSources(); this.playAt(this.inWin(cur) ? cur : st.t0); }
    this.draw();
  },
  slidersChanged() { if (this.it) { const t = this.now(); this.request(this.inWin(t) ? Math.max(this.win.t0 + 4, t) : t); } },
  now() {
    if (!this.playing) return this.pos;
    if (this.srcs.length) return this.pos0 + (this.ctx.currentTime - this.t0ctx);
    return this.el ? this.el.currentTime : this.pos;
  },
  stopSources() { this.srcs.forEach(s => { try { s.onended = null; s.stop(); } catch {} }); this.srcs = []; if (this.el) this.el.pause(); },
  playAt(t) {
    const ctx = this.ensureCtx(); this.stopSources(); this.pos = t;
    if (this.inWin(t)) {
      this.gains = { A: ctx.createGain(), B: ctx.createGain() };
      this.gains.A.connect(ctx.destination); this.gains.B.connect(ctx.destination);
      this.gains.A.gain.value = this.mode === "A" ? 1 : 0; this.gains.B.gain.value = this.mode === "B" ? 1 : 0;
      const off = t - this.win.t0, at = ctx.currentTime + 0.04;
      ["A", "B"].forEach(k => { const s = ctx.createBufferSource(); s.buffer = this.buf[k]; s.connect(this.gains[k]); s.start(at, off); this.srcs.push(s); });
      this.srcs[1].onended = () => { if (!this.playing) return; const end = this.win.t0 + this.win.dur; this.pos = end; this.srcs = [];
        if (end < this.dur - 0.5) { this.playOriginal(end); this.request(end); } else this.pause(); };
      this.t0ctx = at; this.pos0 = t;
    } else this.playOriginal(t);
    this.playing = true; this.tick(); $("pPlay").classList.add("on");
  },
  playOriginal(t) {                          // outside the rendered section: the original plays while VC renders
    this.srcs = []; this.el.currentTime = t; this.el.play().catch(() => {});
    if (this.mode === "B") this.status("Здесь пока оригинал — готовлю обработку…", true);
  },
  play() { if (!this.it) return; const t = this.pos; if (!this.inWin(t)) this.request(t); this.playAt(t); },
  pause() { this.pos = this.now(); this.playing = false; this.stopSources(); cancelAnimationFrame(this.raf); $("pPlay").classList.remove("on"); this.draw(); },
  toggle() { this.playing ? this.pause() : this.play(); },
  stop() { if (this.playing) this.pause(); this.reqT++; },
  seek(t) {
    t = Math.max(0, Math.min(this.dur - 0.1, t)); const was = this.playing;
    if (was) this.stopSources();
    this.pos = t;
    if (!this.inWin(t)) this.request(t);
    if (was) this.playAt(t); else this.draw();
  },
  setMode(m) {
    this.mode = m;
    document.querySelectorAll("#vc-ab button").forEach(b => b.classList.toggle("on", b.dataset.m === m));
    $("player").classList.toggle("orig", m === "A");
    if (this.gains && this.ctx) { const t = this.ctx.currentTime;
      this.gains.A.gain.setTargetAtTime(m === "A" ? 1 : 0, t, 0.012); this.gains.B.gain.setTargetAtTime(m === "B" ? 1 : 0, t, 0.012); }
  },
  status(t, busy, err) { const e = $("pStatus"); e.textContent = t; e.classList.toggle("busy", !!busy); e.classList.toggle("err", !!err); },
  tick() {
    cancelAnimationFrame(this.raf);
    const step = () => {
      if (!this.playing) return;
      const t = this.now();
      if (!this.srcs.length && this.inWin(t) && this.el && !this.el.paused) { this.playAt(t); return; }   // render arrived: switch to A/B
      this.draw(t); this.raf = requestAnimationFrame(step);
    };
    this.raf = requestAnimationFrame(step);
  },
  draw(t) {
    t = t ?? this.pos;
    const c = $("pWave"), dpr = window.devicePixelRatio || 1, W = c.clientWidth, H = c.clientHeight;
    if (!W) return;
    if (c.width !== W * dpr) { c.width = W * dpr; c.height = H * dpr; }
    const g = c.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
    const wv = this.wave, n = wv.length, mx = Math.max(0.05, ...wv.slice(0, 4000));
    if (this.win && this.dur) {
      g.fillStyle = "rgba(126,226,168,.10)";
      g.fillRect(this.win.t0 / this.dur * W, 0, this.win.dur / this.dur * W, H);
    }
    const ph = this.dur ? t / this.dur * W : 0;
    for (let x = 0; x < W; x += 2) {
      const i0 = Math.floor(x / W * n), i1 = Math.max(i0 + 1, Math.floor((x + 2) / W * n));
      let v = 0; for (let i = i0; i < i1 && i < n; i++) v = Math.max(v, wv[i]);
      const h = Math.max(1, Math.sqrt(v / mx) * (H - 6));
      const inw = this.win && x / W * this.dur >= this.win.t0 && x / W * this.dur <= this.win.t0 + this.win.dur;
      g.fillStyle = x < ph ? (inw && this.mode === "B" ? "#7ee2a8" : "#e9e9e9") : (inw ? "#4f7a63" : "#3a3a3a");
      g.fillRect(x, (H - h) / 2, 1.4, h);
    }
    g.fillStyle = "#fff"; g.fillRect(ph - 0.5, 0, 1.5, H);
    $("pTime").textContent = `${fmt(t)} / ${fmt(this.dur)}`;
  },
};

/* ---------------- history drawer ---------------- */
function renderHistory(box, items) {
  if (!items.length) { box.innerHTML = '<div class="empty">Пока пусто. Очищенные файлы появятся здесь.</div>'; return; }
  box.innerHTML = "";
  items.forEach(e => {
    const el = document.createElement("div"); el.className = "hitem"; el.title = "Показать в Finder";
    el.innerHTML = `<div class="badge">VC</div><div class="tx"><span class="name">${esc((e.out || "").split("/").pop())}</span>
      <span class="meta">${esc(VG.fmtWhen(e.ts) + " · " + fmt(e.dur))}</span></div>
      <div class="hacts"><button data-a="del" title="Убрать из истории">${VG.icon.del}</button></div>`;
    el.onclick = (ev) => { if (ev.target.closest("[data-a=del]")) { VG.deleteHistory(e.id); return; } api(`/api/item/${e.id}/reveal`, {}); };
    box.appendChild(el);
  });
}

function syncNeed() {
  const el = $("need"); if (!el) return;
  const m = (VG.prefs && VG.prefs.models && VG.prefs.models.vc) || {};
  const job = m.job || {};
  const missing = !m.installed && job.state !== "running";
  el.classList.toggle("hidden", !missing);
  if (job.state === "running") {
    el.classList.remove("hidden");
    el.querySelector("b").textContent = "Загружаю модели VC…";
    el.querySelector("span").textContent = (job.msg || "") + (job.pct != null ? ` · ${Math.round(job.pct)}%` : "");
    $("needDl").classList.add("hidden");
  } else if (missing) {
    el.querySelector("b").textContent = "Модели VC не установлены";
    el.querySelector("span").textContent = "DeepFilterNet3 и Inworld Voice Isolator нужны, чтобы чистить голос. Около 850 МБ, всё остаётся на этом Mac.";
    $("needDl").classList.remove("hidden");
  }
}

function init() {
  document.querySelectorAll("#vc-engine button").forEach(b => b.onclick = () => saveSettings({ engine: b.dataset.e }).then(() => P.slidersChanged()));
  $("optForce").onchange = (e) => saveSettings({ force: e.target.checked }).then(() => P.slidersChanged());
  document.querySelectorAll("#vc-preset button").forEach(b => b.onclick = () => saveSettings({ preset: b.dataset.p }).then(() => P.slidersChanged()));
  $("panelBtn").onclick = () => saveSettings({ panel: !S.settings.panel });
  $("fromAuto").onclick = () => {
    const it = S.items.find(i => i.id === sel) || S.items.find(i => i.analysis);
    if (!it) return toast("Сначала добавь файл — VC его послушает");
    saveSettings({ preset: "custom", custom: { ...it.analysis.auto, strength: 100 } }).then(() => P.slidersChanged());
  };
  $("lufs").onchange = (e) => saveSettings({ lufs: +e.target.value }).then(() => P.slidersChanged());
  $("optVideo").onchange = (e) => saveSettings({ video: e.target.checked });
  $("outBtn").onclick = async () => {
    if (!window.pywebview) return toast("Выбор папки — в приложении VG");
    const d = await window.pywebview.api.pick_folder(S.settings.out_dir || null);
    if (d) saveSettings({ out_mode: "folder", out_dir: d });
  };
  $("outReset").onclick = () => saveSettings({ out_mode: "next" });
  $("drop").onclick = async () => { if (!window.pywebview) return; addPaths(await window.pywebview.api.pick_files()); };
  $("run").onclick = () => run();
  $("clear").onclick = async () => apply(await api("/api/clear", { done_only: true }));
  $("list").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-a]"); if (!b || b.disabled) return;
    const id = b.dataset.id, a = b.dataset.a;
    if (a === "toggle") { open.has(id) ? open.delete(id) : open.add(id); sel = id; lastKey = ""; renderList(); renderPanel(); return; }
    if (a === "listen") { e.stopPropagation(); P.open(id); return; }
    if (a === "reveal") { api(`/api/item/${id}/reveal`, {}); return; }
    if (a === "remove" || a === "reanalyze") { const r = await api(`/api/item/${id}/${a}`, {}); if (r.ok === false) toast(r.error); else apply(r); }
  });
  $("pPlay").onclick = () => P.toggle();
  $("pClose").onclick = () => P.close();
  document.querySelectorAll("#vc-ab button").forEach(b => b.onclick = () => P.setMode(b.dataset.m));
  const wv = $("pWave"); let drag = false;
  const at = (ev) => { const r = wv.getBoundingClientRect(); return (ev.clientX - r.left) / r.width * P.dur; };
  wv.addEventListener("pointerdown", (ev) => { drag = true; wv.setPointerCapture(ev.pointerId); P.pos = at(ev); P.draw(); });
  wv.addEventListener("pointermove", (ev) => { if (drag && !P.playing) { P.pos = at(ev); P.draw(); } });
  wv.addEventListener("pointerup", (ev) => { if (!drag) return; drag = false; P.seek(at(ev)); });
  window.addEventListener("resize", () => P.it && P.draw());
  poll();
  timer = setInterval(() => { if (VG.mode === "vc" || S.running) poll(); }, 1000);
}
VG.modes.vc = {
  init, renderHistory, P,
  onShow() { lastKey = ""; poll(); syncNeed(); },
  syncNeed,
  onHide() { if (P.playing) P.pause(); },
  onDrop: addPaths,
  onDragOver(on) { $("drop").classList.toggle("over", on); },
  onKey(e) {
    if (!P.it || e.target.closest("input,textarea,select")) return;
    if (e.code === "Space") { e.preventDefault(); P.toggle(); }
    else if (e.key === "b" || e.key === "и") { P.setMode(P.mode === "A" ? "B" : "A"); }
    else if (e.key === "ArrowLeft") P.seek(P.now() - 5); else if (e.key === "ArrowRight") P.seek(P.now() + 5);
  },
};
})();
