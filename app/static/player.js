/* The video player (Dima, 2026-12-25): thin lines, nothing over the picture, notes on the time line. The same file works in VG
   (fileview.js) and on the client's page (server/hub/web), so it needs nothing from VG.
   VGPlay(root, {hls, raw, first: "raw" | "hls", info, title, notes, note(body) -> {notes}, who, pos, lib}) -> {key(e), destroy()} */
(() => {
const S = (p, w = 1.7) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round">${p}</svg>`;
const F = (p) => `<svg viewBox="0 0 24 24" fill="currentColor">${p}</svg>`;
const IC = {
  play: F('<path d="M7 4.6v14.8c0 .8.9 1.3 1.6.8l10.6-7.4a1 1 0 0 0 0-1.6L8.6 3.8C7.900 3.300 7 3.800 7 4.600z"/>'), pause: F('<rect x="6" y="4" width="4.2" height="16" rx="1.2"/><rect x="13.800" y="4" width="4.200" height="16" rx="1.200"/>'),
  back: S('<path d="M4.500 12a7.500 7.500 0 1 0 2.400-5.500L4.500 8.800"/><path d="M4.500 4.500v4.300h4.300"/><text x="12.200" y="15.200" font-size="7.500" font-weight="600" text-anchor="middle" fill="currentColor" stroke="none">10</text>'),
  fwd: S('<path d="M19.500 12a7.500 7.500 0 1 1-2.400-5.500l2.400 2.300"/><path d="M19.500 4.500v4.300h-4.300"/><text x="11.800" y="15.200" font-size="7.500" font-weight="600" text-anchor="middle" fill="currentColor" stroke="none">10</text>'),
  lo: F('<path d="M4 9.500v5h3.200L12 18.500v-13L7.200 9.500z"/>'), mute: F('<path d="M4 9.500v5h3.200L12 18.500v-13L7.200 9.500z"/><path d="M15.500 9.500l5 5M20.500 9.500l-5 5" stroke="currentColor" stroke-width="1.700" stroke-linecap="round"/>'),
  hi: F('<path d="M3 9.500v5h3.200L11 18.500v-13L6.200 9.500z"/><path d="M14 9a4.200 4.200 0 0 1 0 6M16.600 6.600a7.600 7.600 0 0 1 0 10.800" fill="none" stroke="currentColor" stroke-width="1.700" stroke-linecap="round"/>'),
  note: S('<path d="M5 5h14a1.500 1.500 0 0 1 1.500 1.500v9A1.500 1.500 0 0 1 19 17h-7l-4.500 3.500V17H5a1.500 1.500 0 0 1-1.500-1.500v-9A1.500 1.500 0 0 1 5 5z"/>'),
  full: S('<path d="M4 9V5.500A1.500 1.500 0 0 1 5.500 4H9M20 9V5.500A1.500 1.500 0 0 0 18.500 4H15M4 15v3.500A1.500 1.500 0 0 0 5.500 20H9M20 15v3.500a1.500 1.500 0 0 1-1.500 1.500H15"/>'),
  send: S('<path d="M12 19V5M6 11l6-6 6 6"/>', 2), ok: S('<path d="M5 12.500l4.500 4.500L19 7.500"/>', 2), del: S('<path d="M7 7l10 10M17 7L7 17"/>'), copy: S('<rect x="9" y="9" width="11" height="11" rx="2.500"/><path d="M5 15V6a2 2 0 0 1 2-2h8"/>'),
};
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const clock = (s) => { s = Math.max(0, Math.floor(s || 0)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60); return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s % 60).padStart(2, "0"); };
const mem = (k, v) => { try { return v === undefined ? localStorage.getItem("vg.pl." + k) : localStorage.setItem("vg.pl." + k, v); } catch { return null; } };
let libs = {};
const script = (u) => libs[u] = libs[u] || new Promise((ok, no) => { const s = document.createElement("script"); s.src = u; s.onload = ok; s.onerror = () => { delete libs[u]; no(new Error("lib")); }; document.head.appendChild(s); });

window.VGPlay = function (root, o) {
  const i = o.info || {}, sound = !i.vcodec, fps = i.fps || 25;
  root.innerHTML = `<div class="vp${sound ? " snd" : ""}">
    <div class="vp-main">
      <div class="vp-stage"><canvas class="vp-amb" width="24" height="14"></canvas><video playsinline preload="auto"></video>${sound ? `<div class="vp-wave">${IC.hi}</div>` : ""}<div class="vp-spin"></div><div class="vp-flash"></div><div class="vp-msg hidden"></div></div>
      <div class="vp-bar">
        <div class="vp-l"><button data-a="back" title="10 секунд назад  J">${IC.back}</button><button data-a="play" class="big" title="Пробел">${IC.play}</button><button data-a="fwd" title="10 секунд вперёд  L">${IC.fwd}</button></div>
        <div class="vp-c">
          <div class="vp-h"><b title="${esc(o.title)}">${esc(o.title)}</b><span>${o.note ? `<button data-a="notes" title="Комментарии">${IC.note}<em></em></button>` : ""}<button data-a="speed" class="tx" title="Скорость">1×</button><button data-a="q" class="tx" title="Качество">Авто</button><button data-a="full" title="Во весь экран  F">${IC.full}</button></span></div>
          <div class="vp-line" data-line="t"><div class="vp-tr"><i class="b"></i><i class="f"></i></div><div class="vp-marks"></div><u></u><div class="vp-tip"><img alt=""><span></span></div></div>
          <div class="vp-t"><span>0:00</span><span>${clock(i.dur)}</span></div>
        </div>
        <div class="vp-r"><button data-a="mute" title="Без звука  M">${IC.lo}</button><div class="vp-line v" data-line="v"><div class="vp-tr"><i class="f"></i></div><u></u></div><button data-a="loud" title="Громко">${IC.hi}</button></div>
      </div>
    </div>
    ${o.note ? `<div class="vp-notes"><div class="vp-nh"><b>Комментарии</b><button data-a="copy" title="Скопировать списком">${IC.copy}</button><button data-a="notes" title="Свернуть">${IC.del}</button></div><div class="vp-nl"></div>
      <form class="vp-nf">${o.who ? `<input name="who" maxlength="40" placeholder="Твоё имя" autocomplete="name">` : ""}<div><textarea name="text" rows="1" maxlength="3000" placeholder="Что поправить на 0:00?"></textarea><button title="Отправить">${IC.send}</button></div></form></div>` : ""}</div>`;
  const el = root.firstElementChild, $ = (s) => el.querySelector(s), v = $("video"), T = $('[data-line="t"]'), Vl = $('[data-line="v"]');
  let hls = null, mode = null, dead = false, notes = o.notes || [], pin = null, drag = null, want = null, idle = 0, menu = null, amb = 0, saved = 0, tipN = 0;
  const dur = () => (isFinite(v.duration) && v.duration > 0 ? v.duration : i.dur) || 0, now = () => want ?? v.currentTime;
  const last = +(o.pos && mem("p." + o.pos)) || 0, from = last > 20 && last < (i.dur || 0) - 15 ? last : 0;

  /* ---------- the source: the original or pieces of the right size ---------- */
  const say = (t) => { const m = $(".vp-msg"); m.textContent = t || ""; m.classList.toggle("hidden", !t); };
  async function load(m, q) {
    const at = v.readyState ? v.currentTime : want ?? from, on = !v.paused || !mode;
    hls?.destroy(); hls = null; mode = m; say(""); el.classList.add("wait");
    if (m === "raw") { v.src = o.raw; v.currentTime = at; }
    else {
      if (!window.Hls) await script(o.lib || "/static/lib/hls.min.js").catch(() => {});
      if (dead) return;
      const patience = { default: { maxTimeToFirstByteMs: 45000, maxLoadTimeMs: 120000, timeoutRetry: { maxNumRetry: 3, retryDelayMs: 500, maxRetryDelayMs: 4000 }, errorRetry: { maxNumRetry: 12, retryDelayMs: 800, maxRetryDelayMs: 8000 } } };
      if (window.Hls?.isSupported()) {
        hls = new Hls({ startPosition: at, capLevelToPlayerSize: true, maxBufferLength: 28, maxMaxBufferLength: 60, backBufferLength: 60, abrEwmaDefaultEstimate: +mem("bw") || 3e6, fragLoadPolicy: patience, playlistLoadPolicy: patience, manifestLoadPolicy: patience });
        hls.on(Hls.Events.MANIFEST_PARSED, () => { if (q) hls.currentLevel = hls.levels.findIndex(l => Math.min(l.width, l.height) === q || l.url[0].includes(`/${q}/`)); });
        hls.on(Hls.Events.LEVEL_SWITCHED, label); hls.on(Hls.Events.FRAG_BUFFERED, () => mem("bw", Math.round(hls.bandwidthEstimate || 3e6)));
        hls.on(Hls.Events.ERROR, (_, d) => {
          if (!d.fatal) return;
          if (d.type === Hls.ErrorTypes.MEDIA_ERROR && !hls._r) { hls._r = 1; return hls.recoverMediaError(); }
          if (d.type === Hls.ErrorTypes.NETWORK_ERROR && v.currentTime < dur() - 1) { say("Жду связь…"); return setTimeout(() => { if (!dead && hls) { say(""); hls.startLoad(); } }, 3000); }
          say("Не получилось показать это видео");
        });
        hls.loadSource(o.hls + "master.m3u8"); hls.attachMedia(v);
      } else { v.src = o.hls + "master.m3u8"; v.addEventListener("loadedmetadata", () => { v.currentTime = at; }, { once: true }); }
    }
    el.dataset.q = q || ""; label();
    if (on) v.play().catch(() => {});
  }
  function label() { const b = $('[data-a="q"]'), l = hls?.levels?.[hls.currentLevel]; b.textContent = mode === "raw" ? "Оригинал" : el.dataset.q ? el.dataset.q + "p" : "Авто"; b.title = "Качество" + (l && !el.dataset.q ? ` · сейчас ${Math.min(l.width, l.height)}p` : ""); }
  v.addEventListener("error", () => { if (mode === "raw" && o.hls) { o.raw = null; load("hls"); } else if (mode === "hls" && !hls) say("Не получилось показать это видео"); });

  /* ---------- picture of the state ---------- */
  function paint() {
    const d = dur(), t = now(), k = d ? Math.min(100, t / d * 100) : 0;
    T.style.setProperty("--k", k + "%"); $(".vp-t span").textContent = clock(t); $(".vp-t span + span").textContent = clock(d);
    let b = 0; for (let n = 0; n < v.buffered.length; n++) if (v.buffered.start(n) <= t + .5) b = Math.max(b, v.buffered.end(n));
    T.style.setProperty("--b", (d ? Math.min(100, b / d * 100) : 0) + "%");
    if (pin == null && o.note) $("textarea").placeholder = `Что поправить на ${clock(t)}?`;
    const near = notes.filter(n => t >= n.t - .15 && t < n.t + 3).pop()?.id; el.querySelectorAll(".vp-n").forEach(n => n.classList.toggle("now", n.dataset.id === near));
    if (o.pos && Math.abs(t - saved) > 4) { saved = t; mem("p." + o.pos, Math.round(t)); }
  }
  function sound_() { const x = v.muted ? 0 : v.volume; Vl.style.setProperty("--k", x * 100 + "%"); $('[data-a="mute"]').innerHTML = x ? IC.lo : IC.mute; }
  function flash(k) { const f = $(".vp-flash"); f.innerHTML = IC[k]; f.classList.remove("go"); void f.offsetWidth; f.classList.add("go"); }
  const seek = (t) => { t = Math.max(0, Math.min(dur() - .05, t)); want = t; v.currentTime = t; paint(); };
  const toggle = () => { if (v.paused) { v.play().catch(() => {}); flash("play"); } else { v.pause(); flash("pause"); } };
  const vol = (x) => { v.muted = false; v.volume = Math.max(0, Math.min(1, x)); mem("vol", v.volume); };
  v.addEventListener("timeupdate", paint); v.addEventListener("progress", paint); v.addEventListener("durationchange", paint); v.addEventListener("seeked", () => { want = null; paint(); }); v.addEventListener("volumechange", sound_);
  for (const e of ["waiting", "seeking", "loadstart"]) v.addEventListener(e, () => el.classList.add("wait")); for (const e of ["playing", "seeked", "canplay"]) v.addEventListener(e, () => el.classList.remove("wait"));
  const pp = () => { $('[data-a="play"]').innerHTML = v.paused ? IC.play : IC.pause; el.classList.toggle("paused", v.paused); awake(); };
  v.addEventListener("play", pp); v.addEventListener("pause", pp);
  const ctx = $(".vp-amb").getContext("2d"); amb = setInterval(() => { if (v.readyState > 1 && !document.hidden) try { ctx.drawImage(v, 0, 0, 24, 14); } catch {} }, 900);
  function awake() { el.classList.remove("idle"); clearTimeout(idle); if (!v.paused) idle = setTimeout(() => !drag && !menu && el.classList.add("idle"), 2200); }
  el.addEventListener("pointermove", awake);

  /* ---------- lines: time and volume ---------- */
  const part = (L, e) => { const r = L.getBoundingClientRect(); return Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)); };
  let raf = 0;
  el.addEventListener("pointerdown", (e) => {
    if (menu && !e.target.closest(".vp-menu")) shut();
    const m = e.target.closest(".vp-marks i"); if (m) { seek(+m.dataset.t); if (el.classList.contains("side")) show(m.dataset.id); return; }
    const L = e.target.closest("[data-line]"); if (!L || e.button) return; e.preventDefault();
    drag = { L, on: !v.paused }; L.classList.add("drag"); L.setPointerCapture?.(e.pointerId); slide(e);
  });
  function slide(e) {
    const k = part(drag.L, e); if (drag.L === Vl) return vol(k);
    want = k * dur(); paint(); cancelAnimationFrame(raf); raf = requestAnimationFrame(() => { if (drag && (mode === "raw" || inBuf(want))) v.currentTime = want; });
  }
  const inBuf = (t) => { for (let n = 0; n < v.buffered.length; n++) if (t >= v.buffered.start(n) && t <= v.buffered.end(n)) return true; return false; };
  T.addEventListener("pointermove", (e) => {
    const k = part(T, e), t = k * dur(), tip = $(".vp-tip"), r = T.getBoundingClientRect(), n = notes.find(n => Math.abs(n.t - t) / dur() * r.width < 7);
    tip.style.left = `clamp(80px, ${k * 100}%, calc(100% - 80px))`; tip.lastElementChild.textContent = clock(t) + (n ? " · " + n.text.slice(0, 60) : "");
    if (sound || !o.hls) return; const u = `${o.hls}t/${(Math.round(k * 120) / 120 * dur()).toFixed(1)}.jpg`, img = tip.firstElementChild;
    if (img.dataset.u !== u) { img.dataset.u = u; const my = ++tipN; setTimeout(() => { if (my === tipN) img.src = u; }, 60); }
  });
  $(".vp-tip img").addEventListener("load", (e) => e.target.classList.add("on")); $(".vp-tip img").addEventListener("error", (e) => e.target.classList.remove("on"));
  const move = (e) => { if (drag) slide(e); }, up = () => { if (!drag) return; const d = drag; drag = null; d.L.classList.remove("drag"); if (d.L === T) seek(want); };
  window.addEventListener("pointermove", move); window.addEventListener("pointerup", up); window.addEventListener("pointercancel", up);

  /* ---------- buttons ---------- */
  const shut = () => { menu?.remove(); menu = null; };
  function open(b, items) {
    const had = menu?.dataset.for === b.dataset.a; shut(); if (had) return;
    menu = document.createElement("div"); menu.className = "vp-menu"; menu.dataset.for = b.dataset.a;
    menu.innerHTML = items.map(([k, t, on]) => `<button data-k="${k}"${on ? ' class="on"' : ""}>${t}</button>`).join(""); b.parentElement.appendChild(menu);
    menu.onclick = (e) => { const k = e.target.dataset.k; if (k === undefined) return; shut(); if (b.dataset.a === "speed") { v.playbackRate = +k; $('[data-a="speed"]').textContent = String(+k).replace(".", ",") + "×"; } else load(k === "raw" ? "raw" : "hls", +k || 0); };
  }
  function full() {
    const on = document.fullscreenElement || el.classList.contains("full");
    if (on) { if (document.fullscreenElement) document.exitFullscreen(); el.classList.remove("full"); }
    else { el.classList.add("full"); el.requestFullscreen?.().catch?.(() => {}); if (!el.requestFullscreen && v.webkitEnterFullscreen && matchMedia("(pointer:coarse)").matches) { el.classList.remove("full"); v.webkitEnterFullscreen(); } }
    awake();
  }
  const fsc = () => { if (!document.fullscreenElement) el.classList.remove("full"); }; document.addEventListener("fullscreenchange", fsc);
  const side = (on) => { el.classList.toggle("side", on); if (!o.who) mem("side", on ? 1 : 0); };
  function act(a, b) {
    if (a === "play") toggle(); else if (a === "back") seek(now() - 10); else if (a === "fwd") seek(now() + 10); else if (a === "mute") v.muted = !v.muted; else if (a === "loud") vol(1); else if (a === "full") full();
    else if (a === "notes") side(!el.classList.contains("side"));
    else if (a === "speed") open(b, [.5, .75, 1, 1.25, 1.5, 2].map(k => [k, String(k).replace(".", ",") + "×", v.playbackRate === k]));
    else if (a === "q") open(b, [["0", "Авто", mode === "hls" && !el.dataset.q], ...(i.q || []).filter(Boolean).map(q => [q, q + "p", el.dataset.q === String(q)]), ...(o.raw ? [["raw", "Оригинал", mode === "raw"]] : [])]);
    else if (a === "copy") { const t = notes.map(n => `${clock(n.t)}  ${n.text}${n.who ? ` (${n.who})` : ""}`).join("\n"); (window.VG?.copyText ? VG.copyText(t) : navigator.clipboard?.writeText(t)); b.classList.add("did"); setTimeout(() => b.classList.remove("did"), 900); }
  }
  el.addEventListener("click", (e) => {
    const b = e.target.closest("[data-a]"); if (b) { b.blur(); return act(b.dataset.a, b); }
    if (e.target.closest(".vp-stage")) return toggle();
    const n = e.target.closest(".vp-n"); if (!n || e.target.closest("textarea")) return;
    const x = notes.find(y => y.id === n.dataset.id), w = e.target.closest("[data-n]")?.dataset.n;
    if (w === "done") return send({ op: "done", id: x.id, done: !x.done }); if (w === "del") return send({ op: "del", id: x.id });
    seek(x.t); v.pause();
  });
  $(".vp-stage").addEventListener("dblclick", full);

  /* ---------- notes ---------- */
  function draw() {
    if (!o.note) return;
    notes.sort((a, b) => a.t - b.t || a.at - b.at);
    $(".vp-marks").innerHTML = notes.map(n => `<i class="${n.done ? "done" : ""}" data-id="${esc(n.id)}" data-t="${n.t}" style="left:${Math.min(100, n.t / (i.dur || 1) * 100)}%"></i>`).join("");
    const left = notes.filter(n => !n.done).length; $('[data-a="notes"] em').textContent = left || "";
    $(".vp-nl").innerHTML = notes.length ? notes.map(n => `<div class="vp-n${n.done ? " done" : ""}" data-id="${esc(n.id)}"><div><time>${clock(n.t)}</time><small>${esc(n.who)}</small>${o.who ? "" : `<button data-n="done" title="${n.done ? "Вернуть" : "Исправлено"}">${IC.ok}</button>`}${!o.who || n.mine ? `<button data-n="del" title="Удалить">${IC.del}</button>` : ""}</div><p>${esc(n.text)}</p></div>`).join("")
      : `<div class="vp-ne">Останови видео в нужном месте и напиши, что поправить</div>`;
  }
  const show = (id) => el.querySelector(`.vp-n[data-id="${CSS.escape(id)}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  async function send(b) { const r = await o.note(b).catch(() => null); if (r?.notes) { notes = r.notes; draw(); paint(); return true; } say(r?.error || "Не отправилось, попробуй ещё раз"); setTimeout(() => say(""), 2500); return false; }
  if (o.note) {
    const f = $(".vp-nf"), t = f.elements.text;
    if (o.who) { f.elements.who.value = mem("who") || ""; f.elements.who.oninput = () => mem("who", f.elements.who.value); }
    t.addEventListener("focus", () => { if (pin == null) { pin = now(); v.pause(); t.placeholder = `Что поправить на ${clock(pin)}?`; f.classList.add("on"); } });
    t.addEventListener("blur", () => { if (!t.value.trim()) { pin = null; f.classList.remove("on"); } });
    t.addEventListener("input", () => { t.style.height = "auto"; t.style.height = Math.min(160, t.scrollHeight) + "px"; });
    f.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter" && !e.shiftKey && e.target === t) { e.preventDefault(); f.requestSubmit(); } if (e.key === "Escape") { t.value = ""; t.blur(); } });
    f.addEventListener("submit", async (e) => {
      e.preventDefault(); const text = t.value.trim(); if (!text) return t.focus();
      if (await send({ op: "add", t: pin ?? now(), text, who: f.elements.who?.value })) { t.value = ""; t.style.height = ""; pin = null; t.blur(); f.classList.remove("on"); show(notes.find(n => n.text === text)?.id || ""); }
    });
  }

  function key(e) {
    if (/INPUT|TEXTAREA/.test(e.target?.tagName || "") || e.metaKey || e.ctrlKey || e.altKey) return false;
    const k = e.key, c = e.code;
    if (k === " " || c === "KeyK") toggle(); else if (c === "KeyJ") seek(now() - 10); else if (c === "KeyL") seek(now() + 10); else if (k === "ArrowLeft") seek(now() - 5); else if (k === "ArrowRight") seek(now() + 5);
    else if (k === "ArrowUp") vol(v.volume + .1); else if (k === "ArrowDown") vol(v.volume - .1); else if (c === "KeyM") v.muted = !v.muted; else if (c === "KeyF") full();
    else if (c === "Comma" || c === "Period") { v.pause(); seek(now() + (c === "Comma" ? -1 : 1) / fps); } else if (c === "KeyC" && o.note) { side(true); $("textarea").focus(); }
    else if (k === "Escape" && (menu || el.classList.contains("full"))) { menu ? shut() : full(); } else if (/^Digit\d$/.test(c)) seek(dur() * +c[5] / 10); else return false;
    e.preventDefault(); awake(); return true;
  }
  v.volume = mem("vol") != null ? +mem("vol") : 1; sound_(); draw(); side(o.who || notes.length > 0 || mem("side") === "1");
  load(o.first === "raw" && o.raw ? "raw" : "hls"); paint(); pp();
  return { key, el, setNotes(n) { if (JSON.stringify(n) !== JSON.stringify(notes)) { notes = n; draw(); } },
    destroy() { dead = true; clearInterval(amb); clearTimeout(idle); hls?.destroy(); v.removeAttribute("src"); v.load(); window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); window.removeEventListener("pointercancel", up); document.removeEventListener("fullscreenchange", fsc); if (document.fullscreenElement) document.exitFullscreen(); root.innerHTML = ""; } };
};
})();
