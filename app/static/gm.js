/* GM — GigaAM transcription */
(() => {
const $ = (id) => document.getElementById("gm-" + id);
const { esc, fmtClock, toast } = VG;
const screens = ["loading", "dropWrap", "progress", "done", "errorBox"];
let currentJobId = null, lastStatus = null, timer = null, shown = null, previewText = "";

function show(id) {
  if (shown === id) return; shown = id;
  screens.forEach(n => $(n).classList.toggle("hidden", n !== id));
}
function showError(message) { $("errorText").textContent = message; show("errorBox"); }
async function startPath(path) {
  if (!path) return;
  const res = await fetch("/gm/api/transcribe", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path }) });
  const data = await res.json();
  if (!data.ok) { if (res.status === 409 && /Уже идёт/.test(data.error || "")) toast(data.error); else showError(data.error || "Не удалось начать расшифровку"); return; }
  currentJobId = data.job_id; lastStatus = "running";
  $("fname").textContent = path.split("/").pop();
  $("pct").textContent = "0%"; $("bar").style.width = "0%"; $("times").textContent = "0:00 · осталось ~—";
  show("progress");
}
async function pickFile() {
  if (window.pywebview?.api?.pick_file) { const p = await window.pywebview.api.pick_file(); if (p) await startPath(p); return; }
  showError("Выбор файла доступен только в приложении VG.");
}
async function saveFile(fmt) {
  if (!currentJobId) return;
  if (window.pywebview?.api?.save_file) {
    const r = await window.pywebview.api.save_file(currentJobId, fmt);
    if (r && r.ok) toast("Сохранено: " + r.path.split("/").pop()); else if (r && r.error) toast(r.error);
    return;
  }
  window.location.href = `/gm/api/job/${currentJobId}/download?format=${fmt}`;
}
async function openPreview(id) {
  const data = await (await fetch(`/gm/api/job/${id}`)).json();
  if (!data.ok) { toast(data.error || "Запись не найдена"); return; }
  currentJobId = id;
  previewText = data.job.text || "";
  $("previewTitle").textContent = data.job.file_name || "Расшифровка";
  $("previewText").textContent = previewText || "Пусто";
  $("preview").classList.remove("hidden");
}
async function poll() {
  try {
    const data = await (await fetch("/gm/api/state")).json();
    if (data.model_error && !data.model_ready) { showError(data.model_error); lastStatus = "model-error"; return; }
    if (!data.model_ready) { show("loading"); return; }
    if (lastStatus === "model-error") lastStatus = null;
    const job = data.job;
    if (job && job.status === "running") {
      currentJobId = job.id;
      $("fname").textContent = job.file_name || "";
      $("pct").textContent = `${Math.floor(job.progress || 0)}%`;
      $("bar").style.width = `${job.progress || 0}%`;
      $("times").textContent = `${fmtClock(job.elapsed) || "0:00"} · осталось ~${job.eta == null ? "—" : fmtClock(job.eta)}`;
      show("progress"); lastStatus = "running"; return;
    }
    if (job && job.status === "done" && shown === "done" && job.id === currentJobId && job.beside?.length) {
      const m = $("doneMeta");
      if (!m.dataset.b) { m.dataset.b = "1"; m.textContent += " · txt и srt рядом с файлом"; }
    }
    if (job && job.status === "done" && lastStatus === "running") {
      delete $("doneMeta").dataset.b;
      currentJobId = job.id;
      $("doneMeta").textContent = [job.file_name, job.duration ? fmtClock(job.duration) : ""].filter(Boolean).join(" · ");
      show("done"); lastStatus = "done";
      if (VG.drawerOpen() && VG.mode === "gm") VG.refreshHistory();
      return;
    }
    if (job && job.status === "error" && lastStatus === "running") { showError(job.error || "Ошибка расшифровки"); lastStatus = "error"; return; }
    if (shown === "loading" || shown === null) { show("dropWrap"); lastStatus = "idle"; }
  } catch (err) {}
}
function renderHistory(box, items) {
  if (!items.length) { box.innerHTML = '<div class="empty">Пока нет расшифровок</div>'; return; }
  box.innerHTML = "";
  items.forEach(item => {
    const el = document.createElement("div");
    el.className = "hitem";
    const failed = item.status === "error";
    el.title = failed ? (item.error || "Ошибка") : "Открыть текст";
    el.innerHTML = `<div class="badge">${failed ? "!" : "TXT"}</div>
      <div class="tx"><span class="name">${esc(item.file_name || item.id)}</span>
      <span class="meta${failed ? " gone" : ""}">${esc([VG.fmtWhen(item.ts), item.duration != null ? fmtClock(item.duration) : "", failed ? "ошибка" : ""].filter(Boolean).join(" · "))}</span></div>
      <div class="hacts">
        ${failed ? "" : `<button data-a="srt" title="Скачать SRT">${VG.icon.srt}</button>`}
        <button data-a="del" title="Удалить из истории">${VG.icon.del}</button>
      </div>`;
    el.onclick = (ev) => {
      const a = ev.target.closest("[data-a]")?.dataset.a;
      if (a === "del") return VG.deleteHistory(item.id);
      if (a === "srt") { currentJobId = item.id; return saveFile("srt"); }
      if (failed) return toast(item.error || "Ошибка");
      VG.openDrawer(false); openPreview(item.id);
    };
    box.appendChild(el);
  });
}
function init() {
  $("drop").addEventListener("click", pickFile);
  $("pickBtn").addEventListener("click", () => { VG.openDrawer(false); pickFile(); });
  $("previewBtn").addEventListener("click", () => currentJobId && openPreview(currentJobId));
  $("quickSrt").addEventListener("click", () => saveFile("srt"));
  $("closePreview").addEventListener("click", () => $("preview").classList.add("hidden"));
  $("preview").addEventListener("click", e => { if (e.target.id === "gm-preview") $("preview").classList.add("hidden"); });
  $("newBtn").addEventListener("click", () => { $("preview").classList.add("hidden"); lastStatus = "idle"; currentJobId = null; show("dropWrap"); });
  $("retryBtn").addEventListener("click", () => { lastStatus = "idle"; show("dropWrap"); });
  $("dlTxt").addEventListener("click", () => saveFile("txt"));
  $("dlSrt").addEventListener("click", () => saveFile("srt"));
  $("copyTxt").addEventListener("click", () => { if (window.pywebview?.api?.copy) window.pywebview.api.copy(previewText); toast("Текст скопирован"); });
}
VG.modes.gm = {
  init, renderHistory,
  onShow() { poll(); clearInterval(timer); timer = setInterval(poll, 400); },
  onHide() { clearInterval(timer); timer = setInterval(() => { if (lastStatus === "running") poll(); }, 2000); },
  onDrop(paths) { if (shown === "progress") { toast("Уже идёт расшифровка"); return; } startPath(paths[0]); },
  onDragOver(on) { $("drop").classList.toggle("over", on); },
};
})();
