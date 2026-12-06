/* VS — VoiceSwap: translate speech RU<->EN in the same voice */
(() => {
const $ = (id) => document.getElementById("vs-" + id);
const api = (p, b) => VG.api("/vs" + p, b);
const { esc, toast } = VG;
const STEPS = [["prepare","Файл"],["separate","Фон"],["asr","Речь"],["translate","Перевод"],["voices","Голос"],["tts","Озвучка"],["mix","Сведение"]];
const TAG = { ru: "RU", en: "EN" };
let S = {}, PC = {}, timer = null, wasRunning = false, lastJobsKey = "";

function fmtDur(s) { s = Math.round(s || 0); const m = Math.floor(s / 60), r = s % 60; return m ? `${m} мин ${r} с` : `${r} с`; }
async function saveSettings(patch) { const r = await api("/api/settings", patch); S = r.settings; renderSettings(); }
function renderSettings() {
  document.querySelectorAll("#vs-dirSeg button").forEach(b => b.classList.toggle("on", b.dataset.d === S.direction));
  $("optBg").checked = !!S.keep_background; $("optMulti").checked = !!S.multi_speaker;
  $("optVoice").checked = !!S.save_voice; $("optBeside").checked = S.out_mode === "beside";
  $("optPc").checked = S.where === "pc";
  $("pcLabel").textContent = "Рендер на компе" + (S.where === "pc" && !PC.online ? " · не в сети" : PC.busy ? " · " + PC.busy : "");
}
async function addPaths(paths) {
  if (!paths || !paths.length) return;
  const r = await api("/api/jobs", { paths });
  if (r.bad && r.bad.length) toast("Не тот формат: " + r.bad.join(", "));
  if (r.added && r.added.length) toast(r.added.length > 1 ? `Добавлено файлов: ${r.added.length}` : "Добавил в работу");
  poll();
}
function stepHtml(stage, state) {
  const idx = STEPS.findIndex(s => s[0] === stage);
  return STEPS.map(([k, l], i) => `<span class="${state === "done" || i < idx ? "ok" : (i === idx ? "cur" : "")}">${l}</span>`).join("");
}
const seen = new Set();
function renderJobs(jobs) {
  const box = $("jobs");
  const visible = jobs.filter(j => j.state !== "cancelled");
  const key = JSON.stringify(visible.map(j => [j.id, j.state, j.stage, j.src]));
  if (key === lastJobsKey) {
    // same cards: update progress in place so the bar glides instead of being redrawn
    visible.forEach(j => {
      const el = box.querySelector(`.job[data-id="${j.id}"]`); if (!el || j.state !== "running") return;
      const bar = el.querySelector(".bar > i"); if (bar) bar.style.width = (j.progress * 100).toFixed(1) + "%";
      const st = el.querySelector(".st"); if (st) st.textContent = j.msg || j.label || "";
      const pc = el.querySelector(".pc"); if (pc) pc.textContent = Math.floor(j.progress * 100) + "%";
    });
    return;
  }
  lastJobsKey = key;
  box.innerHTML = visible.map(j => {
    const dir = j.src ? `${TAG[j.src]} → ${TAG[j.dst]}` : "";
    let st = j.state === "queued" ? "В очереди" : (j.msg || j.label || "");
    const pc = j.state === "running" ? Math.floor(j.progress * 100) + "%" : "";
    let acts = "";
    if (j.state === "done") { const r = j.result; st = `Готово за ${fmtDur(r.elapsed)} · ${fmtDur(r.duration)} звука${r.speakers > 1 ? ` · голосов: ${r.speakers}` : ""}`;
      acts = `<div class="acts"><button class="btn primary" data-reveal="${esc(r.output)}">Показать в Finder</button><button class="btn" data-open="${esc(r.output)}">Открыть</button></div>`; }
    if (j.state === "error") st = "Ошибка: " + (j.error || "");
    const fresh = !seen.has(j.id); seen.add(j.id);
    return `<div class="job ${j.state}${fresh ? " fresh" : ""}" data-id="${j.id}">
      <div class="top"><div class="nm">${esc(j.name)}</div>${dir ? `<span class="dir">${dir}</span>` : ""}
        <button class="x" title="${j.state === "running" || j.state === "queued" ? "Отменить" : "Убрать"}" data-x="${j.id}" data-st="${j.state}">✕</button></div>
      ${j.state === "running" || j.state === "queued" ? `<div class="bar"><i style="width:${(j.progress * 100).toFixed(1)}%"></i></div><div class="steps">${stepHtml(j.stage, j.state)}</div>` : ""}
      <div class="info"><span class="st">${esc(st)}</span><span class="pc">${pc}</span></div>${acts}</div>`;
  }).join("");
}
async function poll() {
  try {
    const r = await api("/api/state"); S = r.settings; PC = r.pc || {}; renderSettings(); renderJobs(r.jobs);
    const w = $("warn");
    if (!r.models.ok) { w.textContent = "Модели ещё докачиваются — запуск сработает, когда закачка закончится."; w.classList.remove("hidden"); }
    else w.classList.add("hidden");
    const running = r.jobs.some(j => j.state === "running" || j.state === "queued");
    if (wasRunning && !running && VG.drawerOpen() && VG.mode === "vs") VG.refreshHistory();
    wasRunning = running;
  } catch (e) {}
}
function renderHistory(box, items) {
  if (!items.length) { box.innerHTML = '<div class="empty">Пока пусто. Переводы за последнюю неделю появятся здесь.</div>'; return; }
  box.innerHTML = "";
  items.forEach(e => {
    const el = document.createElement("div");
    el.className = "hitem";
    el.title = e.exists ? "Показать в Finder" : "Файл удалён";
    el.innerHTML = `<div class="badge">${TAG[e.src] || "?"}→${TAG[e.dst] || "?"}</div>
      <div class="tx"><span class="name">${esc((e.output || "").split("/").pop())}</span>
      <span class="meta">${esc(VG.fmtWhen(e.ts) + " · " + fmtDur(e.duration))}</span>
      ${e.exists ? "" : '<span class="meta gone">файл удалён</span>'}</div>
      <div class="hacts">
        ${e.exists ? `<button data-a="open" title="Открыть">${VG.icon.link}</button>` : ""}
        ${e.srt ? `<button data-a="srt" title="Показать .srt">${VG.icon.srt}</button>` : ""}
        <button data-a="del" title="Убрать из истории">${VG.icon.del}</button>
      </div>`;
    el.onclick = (ev) => {
      const a = ev.target.closest("[data-a]")?.dataset.a;
      if (a === "del") return VG.deleteHistory(e.id);
      if (a === "open") return api("/api/open", { path: e.output });
      if (a === "srt") return api("/api/reveal", { path: e.srt });
      api("/api/reveal", { path: e.exists ? e.output : "" });
    };
    box.appendChild(el);
  });
}
function init() {
  document.querySelectorAll("#vs-dirSeg button").forEach(b => b.onclick = () => saveSettings({ direction: b.dataset.d }));
  $("optBg").onchange = e => saveSettings({ keep_background: e.target.checked });
  $("optMulti").onchange = e => saveSettings({ multi_speaker: e.target.checked });
  $("optPc").onchange = e => { if (e.target.checked && !PC.online) VG.toast("Комп сейчас не в сети — включи его, иначе задача не пройдёт"); saveSettings({ where: e.target.checked ? "pc" : "mac" }); };
  $("optVoice").onchange = e => saveSettings({ save_voice: e.target.checked });
  $("optBeside").onchange = e => saveSettings({ out_mode: e.target.checked ? "beside" : "downloads" });
  $("openFolder").onclick = () => api("/api/reveal", { path: "" });
  $("drop").onclick = async () => { if (!window.pywebview) return; addPaths(await window.pywebview.api.pick_files()); };
  document.addEventListener("click", async e => {
    if (VG.mode !== "vs") return;
    const t = e.target.closest("#view-vs [data-reveal], #view-vs [data-open], #view-vs [data-x]"); if (!t) return;
    if (t.dataset.reveal) api("/api/reveal", { path: t.dataset.reveal });
    if (t.dataset.open) api("/api/open", { path: t.dataset.open });
    if (t.dataset.x) { const running = t.dataset.st === "running" || t.dataset.st === "queued";
      await api(`/api/jobs/${t.dataset.x}/${running ? "cancel" : "dismiss"}`, {}); poll(); }
  });
  poll();
  timer = setInterval(() => { if (VG.mode === "vs" || wasRunning) poll(); }, 1000);
}
VG.modes.vs = {
  init, renderHistory,
  onShow() { lastJobsKey = ""; poll(); },
  onDrop: addPaths,
  onDragOver(on) { $("drop").classList.toggle("over", on); },
  onBrowserDrop(e) {
    const files = [...(e.dataTransfer?.files || [])], t = Date.now();
    setTimeout(async () => {
      if ((VG.nativeDropAt || 0) >= t - 50) return;
      if (!files.length) return;
      const fd = new FormData(); files.forEach(f => fd.append("file", f));
      toast("Загружаю файл…");
      await fetch("/vs/api/upload", { method: "POST", body: fd }); poll();
    }, 900);
  },
};
})();
