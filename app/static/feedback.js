/* «Сообщить об ошибке»: the round button in the top right corner -> a small sheet: what happened / an idea, photos, videos.
   Files: drop anywhere on the window while the sheet is open, ⌘V, or the «Файлы» button. app/feedback.py sends it. */
(() => {
const $ = (id) => document.getElementById("fb-" + id);
const { esc, toast } = VG;
const IMG = /\.(png|jpe?g|gif|webp|heic|bmp|tiff?)$/i, THUMB = /\.(png|jpe?g|gif|webp)$/i, VID = /\.(mp4|mov|m4v|mkv|webm|avi)$/i;
const PH = { bug: "Что случилось? Например: нажал «Апскейл», а он пишет ошибку", idea: "Что добавить или поменять?" };
let kind = "bug", files = [], busy = false;

const base = (p) => p.split(/[\\/]/).pop();
function paint() {
  document.querySelectorAll("#fb-kind button").forEach(b => b.classList.toggle("on", b.dataset.k === kind));
  $("text").placeholder = PH[kind];
  $("files").innerHTML = files.map((p, i) => {
    const th = THUMB.test(p) ? ` style="background-image:url('/cc/api/media?path=${encodeURIComponent(p).replace(/'/g, "%27")}')"` : "";
    const ext = (p.match(/\.(\w{1,5})$/) || [, "файл"])[1];
    return `<div class="fb-f" title="${esc(base(p))}"><i${th}>${th ? "" : esc(ext.toUpperCase())}</i><span>${esc(base(p))}</span><button type="button" data-i="${i}" aria-label="Убрать">×</button></div>`;
  }).join("");
  $("files").classList.toggle("hidden", !files.length);
  $("send").disabled = busy || (!$("text").value.trim() && !files.length);
  $("send").textContent = busy ? "Отправляю…" : "Отправить";
}
function add(paths) {
  for (const p of paths || []) if (p && !files.includes(p)) files.push(p);
  if (files.length > 10) { files = files.slice(0, 10); toast("Не больше 10 файлов за раз"); }
  paint();
}
async function open() {
  $("sheet").classList.remove("hidden"); VG.fb.open = true; paint();
  setTimeout(() => $("text").focus(), 60);
  try { const r = await VG.api("/api/feedback"); if (!$("name").value) $("name").value = r.name || ""; } catch {}
}
function close() { $("sheet").classList.add("hidden"); $("sheet").classList.remove("over"); VG.fb.open = false; }   // the draft stays
async function send() {
  if (busy || $("send").disabled) return;
  busy = true; paint();
  try {
    const r = await VG.api("/api/feedback", { kind, text: $("text").value, files, name: $("name").value, log: $("log").checked,
      env: { mode: VG.mode, window: innerWidth + "x" + innerHeight, screen: screen.width + "x" + screen.height + "@" + devicePixelRatio } });
    if (!r.ok) { toast(r.error || "Не получилось отправить"); return; }
    $("text").value = ""; files = []; close();
    toast(r.sent ? "Отправлено, спасибо!" : r.sending ? "Спасибо! Файлы отправляются в фоне" : "Сохранил. Уйдёт само, когда сервер ответит");
  } catch { toast("Не получилось отправить"); }
  finally { busy = false; paint(); }
}
function key(e) {
  if (e.key === "Escape") { e.preventDefault(); close(); return; }
  const f = document.activeElement, own = f === $("text") || f === $("name");
  if ((e.metaKey || e.ctrlKey) && !e.altKey) {
    if (e.key === "Enter") { e.preventDefault(); send(); }
    else if (own && window.pywebview && (e.key === "v" || e.key === "м")) { e.preventDefault(); VG.pasteInto(f, add, paint); }
    else if (own && (e.key === "a" || e.key === "ф")) { e.preventDefault(); f.select(); }
  }
}
async function check() {                       // the button is only for people connected to the server by a code (and its owner)
  const r = await VG.api("/api/feedback").catch(() => null);
  if (r) { $("btn").classList.toggle("hidden", !r.on); if (!r.on && VG.fb.open) close(); }
}
VG.fb = { open: false, check, show: open, close, key, acceptsImages: true, onDrop: add,
  onDragOver(on) { $("sheet").classList.toggle("over", on); } };
$("btn").onclick = open;
check();
$("x").onclick = close;
$("send").onclick = send;
$("text").addEventListener("input", paint);
VG.bindImagePaste($("text"), add);
document.getElementById("fb-kind").onclick = (e) => { const b = e.target.closest("[data-k]"); if (b) { kind = b.dataset.k; paint(); $("text").focus(); } };
$("files").onclick = (e) => { const b = e.target.closest("[data-i]"); if (b) { files.splice(+b.dataset.i, 1); paint(); } };
$("pick").onclick = async () => { if (window.pywebview?.api?.pick_any) add(await window.pywebview.api.pick_any()); else toast("Выбор файлов работает в приложении"); };
$("sheet").addEventListener("mousedown", (e) => { if (e.target === $("sheet")) close(); });
})();
