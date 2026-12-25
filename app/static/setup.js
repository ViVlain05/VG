/* First-run wizard (Dima, 2026-12-05): pick modes in plain words → (if the local AI is picked) a quick computer test →
   download only what is needed → VG. Backend: app/setup.py. Shown when <html class="su-boot"> (server-side, no flash). */
(() => {
const $ = (id) => document.getElementById(id);
const esc = (s) => VG.esc(s);
const api = (p, b) => VG.api(p, b);
const gb = (b) => b >= 1e9 ? (b / 1e9).toFixed(b >= 1e10 ? 0 : 1).replace(".", ",") + " ГБ" : Math.max(1, Math.round(b / 1e6)) + " МБ";

const S = "stroke='currentColor' stroke-width='1.6' fill='none' stroke-linecap='round' stroke-linejoin='round'";
const ICON = {
  img: `<svg viewBox='0 0 24 24' ${S}><rect x='3.5' y='4.5' width='17' height='15' rx='3'/><circle cx='9' cy='10' r='1.6'/><path d='M4 17l4.5-4.5 3.5 3.5 2.5-2.5L20 19'/></svg>`,
  chat: `<svg viewBox='0 0 24 24' ${S}><path d='M5 18.5V7a2.5 2.5 0 0 1 2.5-2.5h9A2.5 2.5 0 0 1 19 7v6a2.5 2.5 0 0 1-2.5 2.5H9z'/><path d='M9 9.5h6M9 12.5h3.5'/></svg>`,
  down: `<svg viewBox='0 0 24 24' ${S}><path d='M12 4v11M7.5 10.5 12 15l4.5-4.5'/><path d='M5 19.5h14'/></svg>`,
  cut: `<svg viewBox='0 0 24 24' ${S}><circle cx='7' cy='17' r='2.5'/><circle cx='17' cy='17' r='2.5'/><path d='M8.8 15.2 16 4M15.2 15.2 8 4'/></svg>`,
  text: `<svg viewBox='0 0 24 24' ${S}><path d='M4 7h10M4 11h7'/><rect x='14.5' y='9' width='5' height='8' rx='2.5'/><path d='M12.5 15.5a4.5 4.5 0 0 0 9 0M17 20v-1.5M4 15h5'/></svg>`,
  voice: `<svg viewBox='0 0 24 24' ${S}><path d='M4 6.5h7M7.5 4.5v2M5.5 6.5c.5 2.5 2.5 4.5 5 5.5M10 6.5c-.6 2.6-2.6 4.8-5.5 6'/><path d='M13 20l3.5-8 3.5 8M14.2 17.3h4.6'/></svg>`,
  tr: `<svg viewBox='0 0 24 24' ${S}><path d='M3.5 6h9M8 4v2M5 6c.6 3 2.6 5.3 5.5 6.5M11 6c-.8 3.1-3 5.6-6 7'/><path d='M12.5 20l4-9 4 9M13.9 17h5.2'/></svg>`,
  wave: `<svg viewBox='0 0 24 24' ${S}><path d='M3 12h2M7 8v8M10 5v14M13 9v6M16 7v10M19 10.5v3M21 12h0'/></svg>`,
  codex: `<svg viewBox='0 0 24 24' ${S}><path d='M8.5 8 4.5 12l4 4M15.5 8l4 4-4 4M13.5 5.5l-3 13'/></svg>`,
  grok: `<svg viewBox='0 0 24 24' ${S}><path d='M5 19 19 5M9.5 5.5h-1a4 4 0 0 0-4 4v5M14.5 18.5h1a4 4 0 0 0 4-4v-5'/></svg>`,
  cc: `<svg viewBox='0 0 24 24' ${S}><path d='M12 3.5v4M12 16.5v4M3.5 12h4M16.5 12h4M6 6l2.8 2.8M15.2 15.2 18 18M6 18l2.8-2.8M15.2 8.8 18 6'/></svg>`,
  ok: `<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'><path d='M5 12.5l4.5 4.5L19 7.5'/></svg>`,
  chip: `<svg viewBox='0 0 24 24' ${S}><rect x='6' y='6' width='12' height='12' rx='2.5'/><path d='M9.5 3v3M14.5 3v3M9.5 18v3M14.5 18v3M3 9.5h3M3 14.5h3M18 9.5h3M18 14.5h3'/></svg>`,
};

const W = {
  data: null, step: 0, chosen: new Set(), lai: null, probe: null, parts: [], poll: 0,
  steps() { return ["hello", "modes", ...(this.chosen.has("lai") ? ["test"] : []), "get", "done"]; },

  async open() {
    this.data = await api("/api/setup");
    if (!this.data || !this.data.ok) return;
    $("setup").classList.add("open");
    await this.intro();
    this.go(0, true);
  },

  /* the intro film (static/intro.js, Dima's Pinterest reference #333759022407379112, 2026-12-06): ~28 s with its own
     music, ends on the VG mark, then dissolves into the wizard. Click / Esc skips. */
  async intro() {
    const box = document.createElement("div");
    box.className = "su-intro";
    $("setup").appendChild(box);
    const win = $("setup").querySelector(".su-win");
    win.style.opacity = "0";
    try {
      const film = await window.VGIntro.mountVideo(box, { audio: true });   // the rendered film: light on weak Macs
      await film.play();
    } catch (e) { console.warn("intro", e); }
    $("setup").classList.add("ready");
    const E = "cubic-bezier(.2,.8,.2,1)";
    box.animate([{ opacity: 1, filter: "blur(0)", transform: "scale(1)" }, { opacity: 0, filter: "blur(10px)", transform: "scale(1.03)" }],
                { duration: 650, easing: E, fill: "forwards" });
    await new Promise((f) => setTimeout(f, 420));
    win.animate([{ opacity: 0, transform: "scale(.97)" }, { opacity: 1, transform: "scale(1)" }], { duration: 520, easing: E, fill: "forwards" });
    win.style.opacity = "";
    await new Promise((f) => setTimeout(f, 300));
    box.remove();
  },

  go(i, first) {
    const names = this.steps();
    i = Math.max(0, Math.min(names.length - 1, i));
    const dir = i >= this.step ? 1 : -1;
    this.step = i;
    const name = names[i];
    const box = $("su-stage");
    const old = box.querySelector(".su-page");
    const page = document.createElement("div");
    page.className = "su-page";
    page.innerHTML = this["page_" + name]();
    if (old && !first) {
      old.style.setProperty("--dx", `${-24 * dir}px`);
      old.classList.add("leave");
      setTimeout(() => old.remove(), 380);
    } else if (old) old.remove();
    page.style.setProperty("--dx", `${24 * dir}px`);
    box.appendChild(page);
    $("su-dots").innerHTML = names.map((_, k) => `<i class="${k === i ? "on" : k < i ? "past" : ""}"></i>`).join("");
    this["bind_" + name]?.(page);
  },
  next() { this.go(this.step + 1); },
  back() { this.go(this.step - 1); },

  /* ---------- 1. hello ---------- */
  page_hello() {
    return `<div class="su-hello">
      <div class="su-logo"><img src="/static/vg-logo.svg" alt="VG"></div>
      <h1>Соберём VG под тебя</h1>
      <p>Выбери, чем будешь пользоваться — скачаем только это. Остальное можно включить потом в настройках.</p>
      <button class="su-main" data-go="next">Начать</button></div>`;
  },

  /* ---------- 2. modes ---------- */
  page_modes() {
    const cards = this.data.modes.map(m => `
      <button class="su-card${this.chosen.has(m.key) ? " on" : ""}${m.soon ? " soon" : ""}" data-m="${m.key}" ${m.soon ? "disabled" : ""}>
        <span class="su-ic">${ICON[m.icon] || ""}</span>
        <span class="su-tx"><b>${esc(m.name)}</b><small>${esc(m.text)}</small></span>
        <span class="su-tag">${m.soon ? "в разработке" : esc(m.tag)}</span>
        <span class="su-check">${ICON.ok}</span>
      </button>`).join("");
    return `<header class="su-head"><h2>Что тебе нужно?</h2><p>Отметь режимы. Можно поменять в любой момент.</p></header>
      <div class="su-grid">${cards}</div>
      <footer class="su-foot"><button class="su-ghost" data-go="back">Назад</button><span class="su-sum" id="su-sum"></span>
        <button class="su-main" data-go="next" id="su-modes-next">Дальше</button></footer>`;
  },
  bind_modes(p) {
    const upd = () => {
      const n = this.chosen.size;
      $("su-sum").textContent = n ? `Выбрано: ${n}` : "Выбери хотя бы один";
      $("su-modes-next").disabled = !n;
    };
    p.querySelectorAll(".su-card:not(.soon)").forEach(b => b.onclick = () => {
      const k = b.dataset.m;
      this.chosen.has(k) ? this.chosen.delete(k) : this.chosen.add(k);
      b.classList.toggle("on", this.chosen.has(k));
      this.go_dots(); upd();
    });
    upd();
  },
  go_dots() {
    const names = this.steps();
    $("su-dots").innerHTML = names.map((_, k) => `<i class="${k === this.step ? "on" : k < this.step ? "past" : ""}"></i>`).join("");
  },

  /* ---------- 3. computer test for the local AI ---------- */
  page_test() {
    return `<header class="su-head"><h2>Подберём ИИ под твой компьютер</h2>
      <p>Короткий тест — секунд 10. Посмотрим память, место и скорость, и скажем, какая модель пойдёт спокойно, а какая с натягом.</p></header>
      <div class="su-test" id="su-test">${this.probe?.state === "done" ? this.testResult() : `
        <div class="su-run"><span class="su-ic big">${ICON.chip}</span>
        <button class="su-main" id="su-probe">Запустить тест</button></div>`}</div>
      <footer class="su-foot"><button class="su-ghost" data-go="back">Назад</button><span class="su-sum"></span>
        <button class="su-main" data-go="next" id="su-test-next" ${this.lai ? "" : "disabled"}>Дальше</button></footer>`;
  },
  bind_test(p) {
    const b = p.querySelector("#su-probe");
    if (b) b.onclick = () => this.runProbe();
    this.bindPick();
  },
  async runProbe() {
    $("su-test").innerHTML = `<div class="su-meter"><div class="su-ring"><svg viewBox="0 0 120 120"><circle cx="60" cy="60" r="52"/><circle id="su-arc" cx="60" cy="60" r="52"/></svg><b id="su-pct">0%</b></div><p id="su-step">Начинаю…</p></div>`;
    let r = await api("/api/setup/probe", {});
    while (r && r.probe && r.probe.state === "running") {
      const pct = r.probe.pct || 0;
      const arc = $("su-arc"); if (!arc) return;
      arc.style.strokeDashoffset = String(327 * (1 - pct / 100));
      $("su-pct").textContent = pct + "%";
      $("su-step").textContent = r.probe.step || "";
      await new Promise(f => setTimeout(f, 400));
      r = await api("/api/setup/probe");
    }
    this.probe = r && r.probe;
    if (!this.probe || this.probe.state !== "done") {
      $("su-test").innerHTML = `<p class="su-err">Тест не получился: ${esc(this.probe?.error || "ошибка")}</p><button class="su-main" id="su-probe">Ещё раз</button>`;
      $("su-probe").onclick = () => this.runProbe(); return;
    }
    this.lai = this.lai || this.probe.best;
    $("su-test").innerHTML = this.testResult();
    this.bindPick();
  },
  testResult() {
    const p = this.probe;
    const word = { easy: "Спокойно", tight: "С натягом", no: "Не потянет" };
    const row = m => `
        <button class="su-model fit-${m.fit}${this.lai === m.key ? " on" : ""}" data-k="${m.key}" ${m.fit === "no" ? "disabled" : ""}>
          <span class="su-radio"></span><span class="su-tx"><b>${esc(m.label)}${m.match ? ` <i class="su-match">${m.match} баллов</i>` : ""}</b><small>${esc(m.note)} · ${gb(m.bytes)}${m.installed ? " · уже скачана" : ""}</small></span>
          <span class="su-fit">${word[m.fit]}</span></button>`;
    const rec = p.models.filter(m => m.rec), rest = p.models.filter(m => !m.rec);
    const picked = rest.find(m => m.key === this.lai);
    return `<div class="su-hw"><span>${esc(p.chip)}</span><span>${p.ram_gb} ГБ памяти</span>${p.vram_gb ? `<span>видеопамять ${p.vram_gb} ГБ</span>` : ""}<span>${p.disk_free_gb} ГБ свободно</span>${p.score ? `<span><b>${p.score}</b> баллов из 100</span>` : ""}</div>
      ${rec.length ? `<p class="su-note">Лучшие для этого компьютера:</p>` : `<p class="su-err">Ни одна модель не потянет на этом компьютере.</p>`}
      <div class="su-models">${rec.map(row).join("")}</div>
      ${rest.length ? `<details class="su-more"${picked ? " open" : ""}><summary>Все модели (${p.models.length})</summary>
        <div class="su-models">${rest.map(row).join("")}</div></details>` : ""}
      <p class="su-note">Баллы — насколько модель подходит этому компьютеру: качество ответов и скорость. Выбери сам; другую модель можно скачать позже в меню модели.</p>`;
  },
  bindPick() {
    const nx = $("su-test-next"); if (nx) nx.disabled = !this.lai;
    document.querySelectorAll(".su-model:not([disabled])").forEach(b => b.onclick = () => {
      this.lai = b.dataset.k;
      document.querySelectorAll(".su-model").forEach(x => x.classList.toggle("on", x === b));
      const n = $("su-test-next"); if (n) n.disabled = false;
    });
  },

  /* ---------- 4. downloads ---------- */
  page_get() {
    return `<header class="su-head"><h2>Скачаем нужное</h2><p>Только то, что нужно для выбранных режимов. Можно всё сразу или по одному — загрузка продолжится, даже если закрыть это окно.</p></header>
      <div class="su-parts" id="su-parts"><div class="su-wait">Считаю…</div></div>
      <footer class="su-foot"><button class="su-ghost" data-go="back">Назад</button>
        <button class="su-ghost" id="su-all">Скачать всё</button>
        <button class="su-main" data-go="next" id="su-get-next">Продолжить</button></footer>`;
  },
  async bind_get() {
    await api("/api/setup/modes", { modes: [...this.chosen] });
    if (this.chosen.has("lai") && this.lai) await api("/api/setup/lai", { model: this.lai });
    $("su-all").onclick = () => this.install(this.parts.filter(x => !x.installed && !x.soon).map(x => x.key));
    this.refresh();
    clearInterval(this.poll);
    this.poll = setInterval(() => document.getElementById("su-parts") ? this.refresh() : clearInterval(this.poll), 1500);
  },
  async refresh() {
    const r = await api("/api/setup/parts", { modes: [...this.chosen], lai: this.lai });
    if (!r || !r.ok || !$("su-parts")) return;
    this.parts = r.parts;
    const left = r.parts.filter(x => !x.installed && !x.soon);
    const size = left.reduce((a, x) => a + x.bytes, 0);
    const busy = r.parts.some(x => x.state === "running" || x.state === "queued");
    $("su-all").textContent = left.length ? `Скачать всё · ${gb(size)}` : "Всё на месте";
    $("su-all").disabled = !left.length || busy;
    $("su-get-next").textContent = busy ? "Продолжить, докачается само" : "Продолжить";
    // Windows flicker (2026-12-07): rebuilding the list every 1.5 s blanked the WebView for a frame. Same rows and
    // states -> only the % and bars move; the list is rebuilt only when something really changed.
    const hub = this.chosen.has("cc") ? await api("/api/hub").catch(() => ({})) : null;
    if (hub && hub.claude === false) hub.connected = false;          // a plain code: Claude Code still needs its own
    if (!$("su-parts")) return;
    const sig = r.parts.map(x => [x.key, x.installed, x.soon, x.state, x.state === "running" ? x.msg : "", x.error].join(":")).join("|")
      + (hub ? `|hub:${!!hub.connected}:${hub.name || ""}` : "");
    const box = $("su-parts");
    if (sig === this.partsSig && box.querySelector(".su-part")) {
      r.parts.forEach(x => {
        const row = box.querySelector(`[data-row="${x.key}"]`);
        if (!row) return;
        const pc = row.querySelector(".su-pc"), bar = row.querySelector(".su-bar > i");
        if (pc && x.state === "running") pc.textContent = x.pct + "%";
        if (bar) bar.style.width = x.pct + "%";
      });
      return;
    }
    this.partsSig = sig;
    const html = r.parts.map(x => {
      const st = x.installed ? "done" : x.soon ? "soon" : x.state;
      const right = st === "done" ? `<span class="su-okb">${ICON.ok}</span>`
        : st === "soon" ? `<span class="su-soon">в следующем обновлении</span>`
        : st === "running" || st === "queued" ? `<span class="su-pc">${st === "queued" ? "в очереди" : x.pct + "%"}</span>`
        : `<button class="su-mini" data-k="${x.key}">${st === "error" ? "Ещё раз" : "Скачать"}</button>`;
      const bar = st === "running" ? `<i class="su-bar"><i style="width:${x.pct}%"></i></i>` : "";
      const sub = st === "error" ? `<em>${esc(x.error || "ошибка")}</em>` : st === "running" && x.msg ? esc(x.msg) : esc(x.sub);
      const codex = (x.key === "codex" || x.key === "grok") && x.installed ? `<button class="su-mini" data-login="${x.key}">Войти</button>` : "";
      return `<div class="su-part st-${st}" data-row="${esc(x.key)}"><span class="su-tx"><b>${esc(x.title)}</b><small>${sub}</small>${bar}</span>
        <span class="su-size">${gb(x.bytes)}</span>${codex}${right}</div>`;
    }).join("") + (hub ? this.ccRow(hub) : "")
      || `<div class="su-wait">Для этих режимов ничего качать не нужно</div>`;
    if (!$("su-parts")) return;
    $("su-parts").innerHTML = html;
    $("su-parts").querySelector("[data-pair]")?.addEventListener("click", () => VG.hub.openPair());
    $("su-parts").querySelectorAll("[data-k]").forEach(b => b.onclick = () => this.install([b.dataset.k]));
    $("su-parts").querySelectorAll("[data-login]").forEach(b => b.onclick = async () => {
      const g = b.dataset.login === "grok";
      const r2 = await api(g ? "/cc/api/grok/login" : "/ve/api/codex-login", {});
      VG.toast(r2 && r2.ok ? (g ? "Открыл Терминал — войди в браузере своей подпиской Grok" : "Открыл вход в Codex — закончи в браузере") : (r2 && r2.error) || "Не вышло");
    });
  },
  /* Claude Code runs on a server: nothing to download, the row pairs this Mac by the owner's code */
  ccRow(h) {
    const right = h && h.connected ? `<span class="su-okb">${ICON.ok}</span>` : `<button class="su-mini" data-pair>Ввести код</button>`;
    const sub = h && h.connected ? `подключено · ${esc(h.name || "")}` : "работает на сервере · попроси код у владельца сервера";
    return `<div class="su-part st-${h && h.connected ? "done" : "idle"}"><span class="su-tx"><b>Claude Code</b><small>${sub}</small></span>
      <span class="su-size"></span>${right}</div>`;
  },
  async install(keys) {
    if (!keys.length) return;
    await api("/api/setup/install", { parts: keys });
    this.refresh();
  },

  /* ---------- 5. done ---------- */
  page_done() {
    const names = this.data.modes.filter(m => this.chosen.has(m.key)).map(m => m.name);
    return `<div class="su-hello"><div class="su-logo ok">${ICON.ok}</div><h1>Готово</h1>
      <p>${esc(names.join(" · "))}</p><p class="su-note">Если что-то ещё качается — докачается в фоне. Режимы и модели меняются в настройках (шестерёнка).</p>
      <button class="su-main" id="su-finish">Открыть VG</button></div>`;
  },
  bind_done() {
    $("su-finish").onclick = async () => {
      clearInterval(this.poll);
      await api("/api/setup/done", {});
      $("setup").classList.add("closing");
      setTimeout(() => location.reload(), 420);
    };
  },
};

document.addEventListener("click", (e) => {
  const b = e.target.closest("#setup [data-go]"); if (!b || b.disabled) return;
  b.dataset.go === "next" ? W.next() : W.back();
});
VG.setup = W;
if (document.documentElement.classList.contains("su-boot")) W.open();

/* Top-bar download ring (Dima, 2026-12-07): while models still download after the wizard, a ring next to the top
   right shows the total; a click lists each download. Disappears by itself when everything is on disk. */
const DL = {
  t: 0, open: false, seen: "", dismissed: new Set(),
  async tick() {
    clearTimeout(this.t);
    const gen = this.gen = (this.gen || 0) + 1;          // one loop only, however often tick() is poked
    let r = null;
    if (!document.hidden && !document.documentElement.classList.contains("su-boot")) r = await api("/api/setup/jobs").catch(() => null);
    if (gen !== this.gen) return;
    const jobs = (r && r.ok ? r.jobs : []).filter(j => !(j.state === "error" && this.dismissed.has(j.key + j.error)));
    const active = jobs.some(j => j.state !== "error");
    this.jobs = jobs;
    const btn = $("dlBtn");
    if (btn) {
      btn.classList.toggle("hidden", !jobs.length);
      const run = jobs.filter(j => j.state !== "error");
      const pct = run.length ? run.reduce((a, j) => a + (j.pct || 0), 0) / run.length : 0;
      $("dlArc").style.strokeDashoffset = String(59.7 * (1 - pct / 100));
      btn.title = active ? `Загрузка моделей · ${Math.round(pct)}%` : "Загрузка не удалась";
      if (!jobs.length) this.show(false);
      if (this.open) this.render(jobs);
    }
    this.t = setTimeout(() => this.tick(), active || this.open ? 2000 : 15000);
  },
  render(jobs) {
    const html = jobs.map(j => `<div class="dlp-r"><div class="t"><b>${esc(j.title)}</b><span>${j.state === "queued" ? "в очереди" : j.state === "error" ? "" : (j.pct || 0) + "%"}</span></div>
      ${j.state === "error" ? `<small class="err">${esc(j.error || "ошибка")}</small>` : `<small>${esc(j.msg || "")}</small><i><b style="width:${j.pct || 0}%"></b></i>`}</div>`).join("");
    if (html !== this.seen) { $("dlList").innerHTML = html; this.seen = html; }
  },
  show(on) {
    this.open = on;
    $("dlPop")?.classList.toggle("hidden", !on);
    if (on) { this.seen = ""; this.tick(); }
  },
};
document.addEventListener("click", (e) => {
  if (e.target.closest("#dlBtn")) { DL.show(!DL.open); return; }
  if (DL.open && !e.target.closest("#dlPop")) {
    // closing the list also hides failed downloads already shown (retry lives in the settings)
    (DL.jobs || []).forEach(j => j.state === "error" && DL.dismissed.add(j.key + j.error));
    DL.show(false);
    DL.tick();
  }
});
VG.dl = DL;
DL.tick();
document.addEventListener("visibilitychange", () => { if (!document.hidden) DL.tick(); });
// a download started anywhere (wizard «Скачать», gear) -> wake the ring at once
const _inst = W.install.bind(W);
W.install = async (keys) => { await _inst(keys); DL.tick(); };
})();
