/* VE «Задача» (HIV-7 v28): files / folder / link + plain words -> plan of steps (editable) -> run with progress.
   Lives in the same card list as the podcast projects; ve.js calls VG.veTasks.render() on every state poll. */
(() => {
const G = (id) => document.getElementById(id);
const api = (p, b) => VG.api("/ve" + p, b);
const { esc, toast } = VG;
const short = (p) => String(p || "").replace(/^\/Users\/[^/]+/, "~").replace(/^[A-Za-z]:\\Users\\[^\\]+/, "~");
const base = (p) => String(p || "").split(/[\\/]/).filter(Boolean).pop() || p;   // C:\Папка\файл.mp4 too
const mid = (n, k = 40) => n.length <= k ? n : n.slice(0, Math.ceil(k * .45)) + "…" + n.slice(-Math.floor(k * .55));
const isFile = (p) => /\.[a-z0-9]{2,5}$/i.test(p);
const SVG = (d, w = 2) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
const I = {
  folder: SVG('<path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2.2h7a2 2 0 0 1 2 2v7.8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>'),
  x: SVG('<path d="M6 6l12 12M18 6L6 18"/>'),
  up: SVG('<path d="M7 14l5-5 5 5"/>'), down: SVG('<path d="M7 10l5 5 5-5"/>'),
  ok: SVG('<path d="M5 12.5l4.5 4.5L19 7.5"/>', 2.6), stop: '<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6.5" y="6.5" width="11" height="11" rx="2"/></svg>',
  file: SVG('<path d="M7 3.5h7l4 4V20a.5.5 0 0 1-.5.5h-10A.5.5 0 0 1 7 20z"/><path d="M14 3.5V8h4"/>'),
  link: SVG('<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>'),
};
const UPS_WORD = /(?:ап|об|аб|ав|оп)ск[еэ]й?л|апскей|upscal|topaz|топаз|\b4k\b|2160/i;
const ST = { planning: "Составляю план…", ready: "План готов", running: "Выполняю", waiting_render: "Жду конца рендера", done: "Готово",
  error: "Ошибка", cancelled: "Остановлено" };
let catalog = [], programs = {}, brains = {};
let inputs = [];                       // chips under the input bar (not yet submitted)
const cards = new Map();               // id -> {el, sig}
const open = new Set();
const edits = new Set();               // cards showing the step editor (Dima, 2026-12-09: by default only name, status, steps)
/* the card's name: the words of the task without the links; a bare link -> where it is from */
function nameOf(t) {
  const words = String(t.text || "").replace(/https?:\/\/\S+/g, "").replace(/\s+/g, " ").trim();
  if (words && !/^(скачай|скачать|загрузи|сохрани|download)[.!]?$/i.test(words)) return words.charAt(0).toUpperCase() + words.slice(1);
  const l = (t.links || [])[0] || (String(t.text || "").match(/https?:\/\/\S+/) || [""])[0];
  if (/disk\.yandex|yadi\.sk/i.test(l)) return "Яндекс Диск";
  if (/drive\.google|docs\.google/i.test(l)) return "Google Drive";
  if (/dropbox/i.test(l)) return "Dropbox";
  if (/youtu/i.test(l)) return "YouTube";
  if (/instagram/i.test(l)) return "Instagram";
  if (/tiktok/i.test(l)) return "TikTok";
  return l ? l.replace(/^https?:\/\/(www\.)?/, "").split("/")[0] : "Задача";
}

async function loadCatalog() {
  try { const r = await api("/api/task/catalog"); if (r.ok) { catalog = r.catalog; programs = r.programs; brains = r.brains; } } catch {}
}
const cat = (id) => catalog.find(c => c.id === id) || { label: id, params: [] };

/* ---------- inputs under the bar ---------- */
function addInputs(paths) {
  for (const p of paths || []) if (p && !inputs.includes(p)) inputs.push(p);
  chips(); G("ve-text").focus();
}
function chips() {
  const box = G("ve-chips");
  if (!box) return;
  box.innerHTML = inputs.map((p, i) => `<span class="tchip" title="${esc(p)}">${isFile(p) ? I.file : I.folder}<b>${esc(base(p))}</b><button data-i="${i}" title="Убрать">${I.x}</button></span>`).join("");
  box.classList.toggle("hidden", !inputs.length);
  box.querySelectorAll("button").forEach(b => b.onclick = () => { inputs.splice(+b.dataset.i, 1); chips(); });
  VG.modes.ve?.ibarRefresh?.();
  if (inputs.length) api("/api/task/inspect", { paths: inputs }).then(r => {
    if (!r?.ok || !G("ve-chips")) return;
    let s = G("ve-chips").querySelector(".tinv");
    if (!s) { s = document.createElement("span"); s.className = "tinv"; G("ve-chips").appendChild(s); }
    s.textContent = invText(r);
  });
}
function invText(v) {
  if (!v || !v.count) return "нет медиафайлов";
  const k = v.kinds || {}, n = (x, a, b, c) => x % 10 === 1 && x % 100 !== 11 ? a : (x % 10 >= 2 && x % 10 <= 4 && (x % 100 < 10 || x % 100 >= 20) ? b : c);
  const parts = [];
  if (k.video) parts.push(`${k.video} ${n(k.video, "видео", "видео", "видео")}`);
  if (k.audio) parts.push(`${k.audio} ${n(k.audio, "аудио", "аудио", "аудио")}`);
  if (k.image) parts.push(`${k.image} ${n(k.image, "фото", "фото", "фото")}`);
  if (k.other) parts.push(`${k.other} других`);
  return parts.join(" · ") + (v.duration ? " · " + VG.fmtClock(v.duration) : "");
}
function plusMenu(btn) {
  let m = G("ve-plusmenu");
  if (m) { m.remove(); return; }
  m = document.createElement("div"); m.id = "ve-plusmenu"; m.className = "tmenu";
  m.innerHTML = `<button data-a="files">${I.file}<span>Файлы…</span></button><button data-a="folder">${I.folder}<span>Папка с исходниками…</span></button>
    <div class="tmhint">или перетащи файлы / папку в окно</div>`;
  btn.parentElement.appendChild(m);
  const close = (e) => { if (!m.contains(e.target) && e.target !== btn && !btn.contains(e.target)) { m.remove(); document.removeEventListener("mousedown", close); } };
  setTimeout(() => document.addEventListener("mousedown", close), 0);
  m.onclick = async (e) => {
    const a = e.target.closest("button")?.dataset.a; if (!a) return;
    m.remove();
    const w = window.pywebview?.api;
    if (!w) { toast("Выбор файлов работает в приложении — или перетащи их в окно"); return; }
    if (a === "files") addInputs(await w.pick_files());
    else { const p = await w.pick_folder(inputs[0] || null); if (p) addInputs([p]); }
  };
}

/* ---------- param editors ---------- */
const rangesToText = (v) => (v || []).map(r => `${r[0]}–${r[1]}`).join(", ");
function textToRanges(t) {
  return String(t || "").split(/[,;\n]+/).map(x => x.trim()).filter(Boolean).map(x => x.split(/\s*(?:–|—|-(?=\s*\d)|до|\.\.)\s*/).filter(Boolean)).filter(r => r.length === 2);
}
function paramField(step, spec, editable) {
  const v = step.params[spec.key];
  const dis = editable ? "" : " disabled";
  const k = `data-k="${esc(spec.key)}" data-t="${spec.type}"`;
  let inp;
  switch (spec.type) {
    case "bool": return `<label class="tp tbool"><input type="checkbox" ${k}${v ? " checked" : ""}${dis}><span>${esc(spec.label)}</span></label>`;
    case "select": inp = `<select ${k}${dis}>${(spec.options || []).map(o => `<option${String(o) === String(v) ? " selected" : ""}>${esc(o)}</option>`).join("")}</select>`; break;
    case "ranges": inp = `<input ${k} value="${esc(rangesToText(v))}" placeholder="1:20–3:45, 10:00–12:30"${dis}>`; break;
    case "list": inp = `<input ${k} value="${esc((v || []).join(", "))}"${dis}>`; break;
    case "textarea": inp = `<textarea ${k} rows="2" spellcheck="false" placeholder="ffmpeg -i {in} … {out}"${dis}>${esc(v ?? "")}</textarea>`; break;
    case "range": inp = `<span class="trng"><input ${k} type="range" min="${spec.min ?? 0}" max="${spec.max ?? 100}" step="${spec.step ?? 1}" value="${v ?? spec.default ?? 0}"${dis} oninput="this.nextElementSibling.textContent=this.value==0?'авто':this.value"><b>${!v ? "авто" : esc(v)}</b></span>`; break;
    case "int": case "float": inp = `<input ${k} type="number" step="${spec.type === "int" ? 1 : "any"}" value="${v ?? ""}"${dis}>`; break;
    default: inp = `<input ${k} value="${esc(v ?? "")}"${dis}>`;
  }
  return `<label class="tp${spec.type === "textarea" ? " wide" : ""}"><span>${esc(spec.label)}</span>${inp}</label>`;
}
function readField(el) {
  const t = el.dataset.t;
  if (t === "bool") return el.checked;
  if (t === "ranges") return textToRanges(el.value);
  if (t === "list") return el.value.split(/[,\n]+/).map(x => x.trim()).filter(Boolean);
  if (t === "int" || t === "range") return el.value === "" ? null : parseInt(el.value, 10);
  if (t === "float") return el.value === "" ? null : parseFloat(el.value);
  return el.value;
}

/* ---------- card ---------- */
const editableState = (t) => ["ready", "error", "cancelled"].includes(t.state);
function sig(t) {
  return JSON.stringify([t.state, t.brain, t.notes, t.question, t.out_dir, t.results, t.inputs, t.allow_render, t.error, t.manual,
    t.needs, t.engine_now, t.auto_run,
    t.plan.map(s => [s.id, s.action, s.status, s.params, s.verdict, s.error, (s.outputs || []).length, s.preview, s.suggest])]);
}

/* ---------- requirement cards: «для этого нужно скачать / подключить X» ---------- */
const DL = SVG('<path d="M12 4v11M7 10.5l5 5 5-5M5 19.5h14"/>');
const SPARK = SVG('<path d="M12 3.5l1.9 5.1 5.1 1.9-5.1 1.9L12 17.5l-1.9-5.1-5.1-1.9 5.1-1.9z"/>');
const WAVE = SVG('<path d="M4 12h1.5M8 8v8M12 5v14M16 9v6M20 12h-1.5"/>');
const sz = (b) => b ? VG.fmtSize(b) : "";
function progressHtml(x) {
  if (x.state === "running") return `<div class="trp"><div class="bar"><i style="width:${x.pct || 0}%"></i></div><span>${esc(x.msg || "ставлю")} · ${Math.floor(x.pct || 0)}%</span></div>`;
  if (x.state === "error") return `<div class="trerr">${esc(x.error || "не вышло")}</div>`;
  return "";
}
function dlButton(d) {
  const run = d.state === "running";
  return `<div class="topt dl${run ? " busy" : ""}">
    <button data-a="install" data-parts="${esc((d.parts || []).join(","))}"${run || d.state === "done" ? " disabled" : ""}>${DL}<b>${esc(d.label)}</b><small>${esc([sz(d.bytes), d.note].filter(Boolean).join(" · "))}</small></button>
    ${progressHtml(d)}</div>`;
}
function reqHtml(t) {
  const auto = t.auto_run ? `<div class="trauto">Задача продолжится сама, как только всё будет готово</div>` : "";
  return (t.needs || []).map(c => {
    if (c.kind === "install") {
      const btn = c.state === "running" ? "" : `<button class="btn primary" data-a="install" data-parts="${esc(c.parts.join(","))}">${DL}<span>${c.state === "error" ? "Попробовать ещё раз" : "Скачать"}${c.bytes ? " · " + sz(c.bytes) : ""}</span></button>`;
      return `<div class="treq ${c.state}"><div class="trh"><span class="tri">${WAVE}</span><b>${esc(c.title)}</b></div>
        <div class="trw">${esc(c.why)}</div>${progressHtml(c)}<div class="tra">${btn}</div>${auto}</div>`;
    }
    const ready = (c.options || []).filter(o => o.ready);
    if (c.met) {
      return `<div class="treq met"><div class="trh"><span class="tri">${SPARK}</span><span class="trl">${esc(c.title)}:</span>
        <select data-a="engine" title="Чем делать таймкоды и выжимку">${ready.map(o => `<option value="${esc(o.id)}"${o.id === c.chosen ? " selected" : ""}>${esc(o.label)} — ${esc(o.note || "")}</option>`).join("")}</select></div></div>`;
    }
    const opts = (c.options || []).map(o => {
      if (o.ready) return `<div class="topt"><button data-a="engine" data-e="${esc(o.id)}">${o.kind === "local" ? WAVE : SPARK}<b>${esc(o.label)}</b><small>${esc(o.note || "")}</small></button></div>`;
      if (o.login) return `<div class="topt dim"><button data-a="login" data-who="${esc(o.id)}">${SPARK}<b>${esc(o.label)}</b><small>${esc(o.note || "")} — войти</small></button></div>`;
      if (o.parts) return `<div class="topt dim"><button data-a="install" data-parts="${esc(o.parts.join(","))}"${o.state === "running" ? " disabled" : ""}>${DL}<b>${esc(o.label)}</b><small>${esc(o.note || "")}</small></button>${progressHtml(o)}</div>`;
      return "";
    }).join("");
    const dls = (c.downloads || []).map(dlButton).join("");
    return `<div class="treq"><div class="trh"><span class="tri">${SPARK}</span><b>${esc(c.title)}</b></div><div class="trw">${esc(c.why)}</div>
      ${opts ? `<div class="topts">${opts}</div>` : ""}${dls ? `<div class="trsub">${ready.length ? "или скачать" : "Скачать"}:</div><div class="topts">${dls}</div>` : ""}${auto}</div>`;
  }).join("");
}
/* upscale: what happens to each file; «каждый файл отдельно» → short settings in every row */
const RES = ["4K", "1440p", "1080p", "x2", "x4", "как есть"], SLOW = ["1", "2", "4", "8"];
function sugHtml(s, canEdit) {
  const each = !!s.params.each && canEdit;
  const sel = (r, k, opts, lab) => `<label class="tsf"><span>${lab}</span><select data-pf="${esc(r.name)}" data-k="${k}" data-t="select">${opts.map(o => `<option${String(o) === String(r[k]) ? " selected" : ""}>${esc(o)}</option>`).join("")}</select></label>`;
  const rows = s.suggest.map(r => each
    ? `<div class="tsugr each${r.skip ? " skip" : ""}">
        <label class="tsk" title="Делать этот файл"><input type="checkbox" data-pf="${esc(r.name)}" data-k="skip" data-t="notbool"${r.skip ? "" : " checked"}></label>
        <b title="${esc(r.name)}">${esc(mid(r.name))}</b><span class="tsrc">${esc(r.src)} → ${esc(r.out)}</span>
        ${sel(r, "res", RES, "")}${sel(r, "slowmo", SLOW, "плавнее")}
        <label class="tsf"><span>fps</span><input data-pf="${esc(r.name)}" data-k="fps" data-t="float" type="number" value="${r.fps ?? ""}" placeholder="как есть"></label>
        <label class="tsf"><span>дорисовка</span><input data-pf="${esc(r.name)}" data-k="details" data-t="int" type="number" min="0" max="100" step="5" value="${r.details || ""}" placeholder="авто"></label>
      </div>`
    : `<div class="tsugr"><b title="${esc(r.name)}">${esc(mid(r.name))}</b><span>${esc(r.src)}</span><span>→ ${esc(r.out)}</span><span>${esc(r.model)}</span><span>${esc(r.extra || "")}</span></div>`).join("");
  const n = s.suggest.length, on = s.suggest.filter(r => !r.skip).length;
  return `<div class="tsug${each ? " each" : ""}"><div class="tsugh">${each ? `Каждый файл отдельно · делаю ${on} из ${n}` : `Одни настройки на все ${n}${s.params.model === "auto" ? " · модель под каждый файл сама" : ""}`}:</div>${rows}</div>`;
}
function stepHtml(t, s, i, editable) {
  const spec = cat(s.action);
  const canEdit = editable && s.status !== "done";
  const verdict = s.verdict ? `<span class="tverd ${s.verdict.kind}">${s.verdict.kind === "deny" ? "нельзя" : s.verdict.kind === "ask" ? "спрошу" : "можно"}${s.verdict.reason ? ": " + esc(s.verdict.reason) : ""}</span>` : "";
  const fields = (spec.params || []).map(p => paramField(s, p, canEdit)).join("");
  return `<div class="tstep ${s.status}" data-sid="${s.id}">
    <div class="tsh">
      <span class="tn">${s.status === "done" ? I.ok : i + 1}</span>
      <b>${esc(s.label)}</b>${s.heavy ? '<span class="theavy" title="Тяжёлый шаг: ждёт конца рендера в Premiere / AE / AME">тяжёлый</span>' : ""}
      <span class="tsm">${esc(s.status === "error" ? (s.error || "ошибка") : (s.msg || (s.why || "")))}</span>
      <span class="tsp">${s.status === "running" ? Math.floor(s.pct || 0) + "%" : ""}</span>
      ${canEdit ? `<span class="tsa"><button class="ib" data-a="up" title="Выше">${I.up}</button><button class="ib" data-a="down" title="Ниже">${I.down}</button><button class="ib danger" data-a="rm" title="Убрать шаг">${I.x}</button></span>` : ""}
    </div>
    ${s.status === "running" ? `<div class="bar"><i style="width:${s.pct || 0}%"></i></div>` : ""}
    ${fields ? `<div class="tps">${fields}</div>` : ""}${verdict}
    ${(s.suggest || []).length ? sugHtml(s, canEdit) : ""}
    ${s.status === "done" && s.preview ? `<div class="tprev">${esc(s.preview)}</div>${(s.outputs || []).slice(0, 1).map(p => `<div class="tprevb"><button class="btn ghost" data-a="openfile" data-p="${esc(p)}">Открыть</button><button class="btn ghost" data-a="reveal" data-p="${esc(p)}">Показать в папке</button></div>`).join("")}` : ""}
  </div>`;
}
function body(t) {
  const editable = editableState(t);
  const notes = [...(t.notes || []), ...(t.manual || [])].map(n => `<div class="tnote">${esc(n)}</div>`).join("") +
    (t.question ? `<div class="tnote q">${esc(t.question)}</div>` : "");
  const inv = `<div class="tinputs">${(t.inputs || []).map(p => `<span class="tchip sm" title="${esc(p)}">${isFile(p) ? I.file : I.folder}<b>${esc(base(p))}</b></span>`).join("")}
    ${(t.links || []).map(l => `<span class="tchip sm" title="${esc(l)}">${I.link}<b>${esc(l.replace(/^https?:\/\/(www\.)?/, "").slice(0, 34))}</b></span>`).join("")}
    <span class="tinv">${esc(invText(t.inventory))}</span></div>`;
  const steps = t.plan.map((s, i) => stepHtml(t, s, i, editable)).join("") ||
    (t.state === "planning" ? `<div class="tempty">${esc(t.msg || "Составляю план…")}</div>` : `<div class="tempty">План пустой — добавь шаг ниже или перепланируй</div>`);
  const add = editable ? `<div class="tadd"><select data-a="add"><option value="">＋ Добавить шаг…</option>${catalog.map(c => `<option value="${c.id}"${c.available ? "" : " disabled"}>${esc(c.label)}${c.available ? "" : " — нет программы"}</option>`).join("")}</select></div>` : "";
  const out = `<div class="tout"><span>${t.beside ? "Рядом с исходником:" : "Куда:"}</span><b class="vpath link" data-a="openout" title="${esc(t.out_dir)}">${esc(short(t.out_dir))}</b>${editable ? `<button class="btn ghost" data-a="pickout">Выбрать…</button>` : ""}</div>`;
  const br = brains || {};
  const opts = ["router", "rules", "claude", "codex", "local", "local_load"].filter(k => br[k]).map(k => `<option value="${k}"${br[k].ready ? "" : " disabled"}>${esc(br[k].label)}${br[k].ready ? "" : " — нет"}</option>`).join("");
  let btns = "";
  if (t.state === "ready" || t.state === "cancelled") btns = `<button class="btn primary" data-a="run">Запустить</button><select class="btn sel" data-a="replan" title="Составить план заново"><option value="">Перепланировать…</option>${opts}</select>`;
  else if (t.state === "error") btns = `<button class="btn primary" data-a="retry">Продолжить</button><button class="btn" data-a="restart">Начать заново</button>`;
  else if (t.state === "running") btns = `<button class="btn" data-a="cancel">Остановить</button>`;
  else if (t.state === "waiting_render") btns = `<button class="btn primary" data-a="allow_render">Всё равно запустить</button><button class="btn" data-a="cancel">Остановить</button>`;
  else if (t.state === "done") btns = `<button class="btn primary" data-a="open">${t.beside ? "Показать файл" : "Открыть папку"}</button><button class="btn" data-a="restart">Сделать ещё раз</button>`;
  const rs = [...(t.results || [])].sort((a, b) => (/\.(jpe?g|png|txt|srt|json|xml)$/i.test(a) ? 1 : 0) - (/\.(jpe?g|png|txt|srt|json|xml)$/i.test(b) ? 1 : 0));
  t = { ...t, results: rs };
  const res = (t.results || []).length ? `<div class="tres">${t.results.slice(0, 12).map(p => `<button data-a="reveal" data-p="${esc(p)}" title="${esc(p)}">${I.file}<span>${esc(mid(base(p)))}</span></button>`).join("")}${t.results.length > 12 ? `<span class="tinv">ещё ${t.results.length - 12}</span>` : ""}</div>` : "";
  const stepErr = t.plan.some(s => s.status === "error" && s.error === t.error);   // already on the step line
  const err = t.state === "error" && t.error && !stepErr ? `<div class="vnote err">${esc(t.error)}</div>` : "";
  if (editable) btns += `<button class="btn ghost tedit" data-a="edit">${edits.has(t.id) ? "Готово" : "Настроить"}</button>`;
  const log = (t.log || []).length ? `<details class="tlog"><summary>Журнал</summary><pre>${esc(t.log.join("\n"))}</pre></details>` : "";
  return inv + notes + reqHtml(t) + `<div class="tsteps">${steps}</div>` + add + out + err + res + `<div class="vacts">${btns}</div>` + log;
}
/* ---------- Апскейл: its own scene (video left, big settings right, file by file) + a bare progress card ---------- */
const isUps = (t) => (t.plan || []).length === 1 && t.plan[0].action === "topaz_video";
const vurl = (p) => "/cc/api/media?path=" + encodeURIComponent(p);
const sceneSeen = new Set();
let scene = null;
function upsRows(t) {
  const st = t.plan[0], rows = (st.suggest || []).filter(r => !r.skip), n = rows.length || 1;
  const sp = st.status === "done" ? 100 : (st.pct || 0);
  return rows.map((r, k) => ({ ...r, pct: Math.max(0, Math.min(100, (sp * n / 100 - k) * 100)) }));
}
function upsBody(t) {
  const st = t.plan[0], rows = upsRows(t);
  const live = ["running", "waiting_render", "done", "error", "cancelled"].includes(t.state) && st.status !== "todo";
  const list = rows.map(r => `<div class="ups-row" data-n="${esc(r.name)}"><span class="nm" title="${esc(r.path || r.name)}">${esc(mid(r.name, 56))}</span>`
    + (live ? `<div class="bar"><i style="width:${r.pct}%"></i></div><span class="pc">${Math.floor(r.pct)}%</span>`
      : `<span class="to">${esc(r.out)}${r.extra ? " · " + esc(r.extra) : ""}</span>`) + `</div>`).join("")
    || `<div class="tempty">${esc(t.state === "planning" ? "Смотрю исходники…" : "Не вижу видео в исходниках")}</div>`;
  const err = t.state === "error" && t.error ? `<div class="vnote err">${esc(t.error)}</div>` : "";
  let btns = "";
  if (t.state === "ready" || t.state === "cancelled") btns = `<button class="btn primary" data-a="ups_scene">Настроить</button><button class="btn" data-a="run">Запустить</button>`;
  else if (t.state === "running" || t.state === "waiting_render") btns = `<button class="btn" data-a="cancel">Остановить</button>`;
  else if (t.state === "error") btns = `<button class="btn primary" data-a="retry">Продолжить</button><button class="btn" data-a="ups_again">Сделать ещё раз</button>`;
  else if (t.state === "done") btns = `<button class="btn primary" data-a="open">${t.beside ? "Показать файл" : "Открыть папку"}</button><button class="btn" data-a="ups_again">Сделать ещё раз</button>`;
  return `<div class="ups-list">${list}</div>${err}<div class="ups-to">${t.beside ? "Рядом с исходником" : "Куда"}: <b class="link" data-a="openout" title="${esc(t.out_dir)}">${esc(short(t.out_dir))}</b></div><div class="vacts">${btns}</div>`;
}
const UT = (k, v, label, cur) => `<button type="button" class="ups-tile${String(cur ?? "") === String(v) ? " on" : ""}" data-k="${k}" data-v="${esc(v)}">${label}</button>`;
function openScene(t) {
  const st = t.plan[0], rows = st.suggest || [];
  if (!rows.length || G("ups-scene")) return;
  sceneSeen.add(t.id);
  const files = {};
  rows.forEach(r => files[r.name] = { res: r.res, slowmo: r.slowmo, fps: r.fps ?? "", details: r.details || 0, skip: !!r.skip });
  scene = { id: t.id, sid: st.id, i: 0, rows, files, common: { ...st.params } };
  const el = document.createElement("div"); el.className = "ups-scene enter"; el.id = "ups-scene";
  el.style.setProperty("--ups-top", Math.round(document.querySelector(".topbar")?.getBoundingClientRect().bottom || 78) + "px");   // under the top bar
  G("view-ve").appendChild(el); G("ve-wrap").classList.add("ups-away");
  drawScene();
  el.onclick = onScene; el.onchange = onScene;
  el.oninput = (e) => { if (e.target.classList.contains("ups-range")) el.querySelector(".ups-dv").textContent = +e.target.value ? e.target.value : "авто"; };
  requestAnimationFrame(() => requestAnimationFrame(() => el.classList.remove("enter")));
}
function closeScene() {
  const el = G("ups-scene"); if (!el) return;
  el.querySelector("video")?.pause();
  el.classList.add("leaving"); G("ve-wrap").classList.remove("ups-away");
  setTimeout(() => el.remove(), 320); scene = null;
}
function drawScene() {
  const el = G("ups-scene"), s = scene, r = s.rows[s.i], f = s.files[r.name], n = s.rows.length, last = s.i === n - 1;
  const sel = (k, opts) => `<label class="ups-ms"><span>${{ model: "Модель", codec: "Кодек", mode: "Режим" }[k]}</span><select data-c="${k}">${opts.map(o => `<option${String(o) === String(s.common[k]) ? " selected" : ""}>${esc(o)}</option>`).join("")}</select></label>`;
  const spec = (k) => (cat("topaz_video").params || []).find(p => p.key === k)?.options || [];
  el.innerHTML = `<div class="ups-head"><b>Апскейл</b><span>${n > 1 ? `файл ${s.i + 1} из ${n}` : ""}</span><button type="button" class="ib" data-u="close" title="Свернуть — настройки сохранятся">${I.x}</button></div>
    <div class="ups-main">
      <div class="ups-vid"><video src="${vurl(r.path)}" autoplay muted loop playsinline controls></video>
        <div class="ups-cap"><b title="${esc(r.path)}">${esc(mid(r.name, 70))}</b><span>${esc(r.src)}</span></div></div>
      <div class="ups-set${f.skip ? " skip" : ""}">
        <div class="ups-g"><label>Разрешение</label><div class="ups-tiles">${[["4K", "4K"], ["1440p", "1440p"], ["1080p", "1080p"], ["x2", "×2"], ["x4", "×4"], ["как есть", "Как есть"]].map(([v, l]) => UT("res", v, l, f.res)).join("")}</div></div>
        <div class="ups-g"><label>Замедлить</label><div class="ups-tiles">${[["1", "Нет"], ["2", "2×"], ["4", "4×"], ["8", "8×"]].map(([v, l]) => UT("slowmo", v, l, f.slowmo)).join("")}</div></div>
        <div class="ups-g"><label>FPS</label><div class="ups-tiles">${[["", "Как есть"], ["30", "30"], ["50", "50"], ["60", "60"]].map(([v, l]) => UT("fps", v, l, f.fps)).join("")}</div></div>
        <div class="ups-g"><label>Дорисовка деталей <b class="ups-dv">${f.details ? f.details : "авто"}</b></label><input type="range" class="ups-range" min="0" max="100" step="5" value="${f.details || 0}"></div>
        <label class="ups-skip"><input type="checkbox" data-u="skip"${f.skip ? " checked" : ""}><span>Пропустить этот файл</span></label>
        <details class="ups-more"${f.fps === "120" ? " open" : ""}><summary>Ещё настройки</summary><div><div class="ups-ms ups-rare"><span>FPS</span>${UT("fps", "120", "120", f.fps)}</div>${sel("model", spec("model"))}${sel("codec", spec("codec"))}${sel("mode", spec("mode"))}</div></details>
      </div>
    </div>
    <div class="ups-foot"><button type="button" class="btn" data-u="back"${s.i ? "" : " disabled"}>Назад</button>${n > 1 ? `<button type="button" class="ups-link" data-u="all">Применить ко всем</button>` : ""}<span class="sp"></span><button type="button" class="btn primary" data-u="next">${last ? "Запустить" : "Далее"}</button></div>`;
}
function scenePlan() {
  const s = scene;
  return [{ id: s.sid, action: "topaz_video", params: { ...s.common, each: true, files: s.files } }];
}
async function onScene(e) {
  const s = scene; if (!s) return;
  const el = e.target, f = s.files[s.rows[s.i].name];
  if (e.type === "change") {
    if (el.classList.contains("ups-range")) f.details = +el.value;
    else if (el.dataset.u === "skip") { f.skip = el.checked; G("ups-scene").querySelector(".ups-set").classList.toggle("skip", f.skip); }
    else if (el.dataset.c) s.common[el.dataset.c] = el.value;
    return;
  }
  const b = el.closest("button"); if (!b) return;
  if (b.dataset.k) {
    const k = b.dataset.k;
    f[k] = k === "fps" && b.dataset.v === "120" && f.fps === "120" ? "" : b.dataset.v;     // the rare 120 tile toggles off
    G("ups-scene").querySelectorAll(`.ups-tile[data-k="${k}"]`).forEach(x => x.classList.toggle("on", x.dataset.v === String(f[k])));
    return;
  }
  const u = b.dataset.u;
  if (u === "back" && s.i > 0) { s.i--; drawScene(); }
  else if (u === "all") { Object.keys(s.files).forEach(k => { s.files[k] = { ...f, skip: s.files[k].skip }; }); toast("Эти настройки — на все файлы"); }
  else if (u === "close") { const id = s.id; await post(id, "update", { plan: scenePlan() }); closeScene(); }
  else if (u === "next") {
    if (s.i < s.rows.length - 1) { s.i++; drawScene(); return; }
    if (Object.values(s.files).every(x => x.skip)) { toast("Все файлы пропущены"); return; }
    const id = s.id, plan = scenePlan();
    closeScene();
    await post(id, "run", { plan });
  }
}
function skeleton(t) {
  const el = document.createElement("div");
  el.className = "vcard tcard enter open"; el.dataset.id = t.id;
  el.innerHTML = `<div class="vtop"><div class="vtt"><div class="vtitle"><span class="vtag tk">Задача</span><b class="vname"></b><span class="tst"></span><span class="vtag tb"></span></div></div>
    <div class="vsum"><div class="bar"><i></i></div><span class="vpct"></span></div>
    <div class="tctl"><i class="tspin" title="Разбираю задачу…"></i><button class="ib tfold" data-a="fold" title="Свернуть / развернуть">${I.down}</button><button class="ib topen" data-a="open" title="Открыть папку результатов">${I.folder}</button><button class="ib danger" data-a="dismiss" title="Убрать карточку (файлы останутся)">${I.x}</button></div></div>
    <div class="tstate"></div><div class="tbody"></div>`;
  el.addEventListener("click", (e) => onClick(t.id, e));
  el.addEventListener("change", (e) => onChange(t.id, e));
  el.querySelector(".vtt").onclick = () => { el.classList.toggle("open"); if (el.classList.contains("open")) open.add(t.id); else open.delete(t.id); };
  open.add(t.id);
  requestAnimationFrame(() => requestAnimationFrame(() => el.classList.remove("enter")));
  return el;
}
function update(c, t) {
  const el = c.el;
  el.className = el.className.replace(/\b(planning|ready|running|waiting_render|done|error|cancelled|waiting)\b/g, "").trim() + " " + t.state +
    (t.state === "waiting_render" ? " waiting" : "");
  const ups = isUps(t), plan = t.state === "planning";
  el.classList.toggle("ups", ups);
  el.classList.toggle("plan", plan);       // while the task is being understood: one slim line + a spinner
  el.querySelector(".vname").textContent = ups || (plan && UPS_WORD.test(t.text || "")) ? "Апскейл" : nameOf(t);
  el.querySelector(".vname").title = t.text || "";
  el.querySelector(".tb").textContent = "";
  el.classList.toggle("edit", edits.has(t.id) && editableState(t));
  const showPct = ["running", "waiting_render", "done"].includes(t.state);
  el.querySelector(".vsum").classList.toggle("hidden", !showPct);
  el.querySelector(".vsum .bar > i").style.width = (t.pct || 0) + "%";
  el.querySelector(".vpct").textContent = showPct ? Math.floor(t.pct || 0) + "%" : "";
  const eta = t.eta && t.state === "running" ? " · осталось ~" + VG.fmtClock(t.eta) : "";
  el.querySelector(".tst").textContent = !ups ? "" : t.state === "running" ? (t.eta ? "~" + VG.fmtClock(t.eta) : "")
      : t.state === "waiting_render" ? "жду рендер" : t.state === "error" ? "ошибка" : "";
  el.querySelector(".tstate").textContent = ups ? "" : (ST[t.state] || t.state) + (t.state === "running" || t.state === "waiting_render" ? (t.msg ? ": " + t.msg : "") + eta : "");
  const s = sig(t);
  const focused = el.contains(document.activeElement) && /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
  if (ups && s === c.sig && t.state === "running") {       // light update: per-file percents
    upsRows(t).forEach(r => {
      const row = [...el.querySelectorAll(".ups-row")].find(x => x.dataset.n === r.name); if (!row) return;
      const i = row.querySelector(".bar > i"); if (i) i.style.width = r.pct + "%";
      const p = row.querySelector(".pc"); if (p) p.textContent = Math.floor(r.pct) + "%";
    });
  }
  if (s !== c.sig && !focused) {
    const det = el.querySelector(".tlog")?.open;
    el.querySelector(".tbody").innerHTML = ups ? upsBody(t) : body(t);
    if (det) el.querySelector(".tlog").open = true;
    c.sig = s;
  } else if (t.state === "running") {               // light update: only progress / messages
    t.plan.forEach(st => {
      const row = el.querySelector(`.tstep[data-sid="${st.id}"]`); if (!row) return;
      const i = row.querySelector(".bar > i"); if (i) i.style.width = (st.pct || 0) + "%";
      const p = row.querySelector(".tsp"); if (p) p.textContent = st.status === "running" ? Math.floor(st.pct || 0) + "%" : "";
      const m = row.querySelector(".tsm"); if (m && st.msg) m.textContent = st.msg;
    });
    const pre = el.querySelector(".tlog pre"); if (pre) pre.textContent = (t.log || []).join("\n");
  }
  c.t = t;
}
/* ---------- the slim card (Dima, 2026-12-10: «как раньше» — the podcast card's look): title + thin overall bar;
   open: one thin line per source / step, the folder, the words of the task. No plan editor, no buttons, no log. ---------- */
const isSlim = (t) => !isUps(t) && !(t.state === "planning" && UPS_WORD.test(t.text || ""));
const PLAY = '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5.8v12.4a.8.8 0 0 0 1.2.7l9.9-6.2a.8.8 0 0 0 0-1.4L9.2 5.1A.8.8 0 0 0 8 5.8z"/></svg>';
function slimSkeleton(t) {
  const el = document.createElement("div");
  if (Date.now() / 1000 - (t.created || 0) < 120) open.add(t.id);        // a task just given: open, the lines visible
  el.className = "vcard tslim enter" + (open.has(t.id) ? " open" : ""); el.dataset.id = t.id;
  el.innerHTML = `
    <div class="vtop">
      <div class="vtt"><div class="vtitle"><b class="vname"></b></div></div>
      <div class="vsum"><div class="bar"><i></i></div><span class="vpct">0%</span></div>
      <div class="vctl">
        <button class="ib vfolder" data-a="open" title="Открыть папку">${I.folder}</button>
        <button class="ib danger tx" data-a="del" title="Удалить задачу">${I.x}</button>
        <button class="ib varrow" data-a="fold" title="Подробнее">${I.down}</button>
        <button class="ib tstop" data-a="stop" title="Остановить">${I.stop}</button>
      </div>
    </div>
    <div class="vfold vmore"><div class="vfold-in">
      <div class="vpath link" data-a="openout"></div>
      <div class="tdesc"></div>
      <div class="vstages"></div>
      <div class="vnote"></div>
      <div class="treqs"></div>
      <div class="vacts"></div>
    </div></div>`;
  el.addEventListener("click", (e) => onClick(t.id, e));
  el.addEventListener("change", (e) => onChange(t.id, e));
  el.querySelector(".vtt").addEventListener("click", () => toggleOpen(t.id));
  el.querySelector(".vsum").addEventListener("click", () => toggleOpen(t.id));
  requestAnimationFrame(() => requestAnimationFrame(() => el.classList.remove("enter")));
  return el;
}
function toggleOpen(id) {
  const c = cards.get(id); if (!c) return;
  const o = !c.el.classList.contains("open");
  c.el.classList.toggle("open", o);
  if (o) open.add(id); else open.delete(id);
  c.el.querySelector(".varrow").title = o ? "Свернуть" : "Подробнее";
}
/* the lines: every source file of a step that has them (downloads), otherwise one line per step */
function slimRows(t) {
  const rows = [], cur = t.plan.findIndex(s => s.status === "running");
  t.plan.forEach((s, i) => {
    const done = s.status === "done", run = s.status === "running";
    const st = done ? "ok" : run ? "cur" : s.status === "error" ? "cur err" : (cur >= 0 && i > cur) || s.status === "todo" ? "wait" : "";
    const items = s.items || [];
    if (items.length) items.forEach((it, k) => {
      const p = done ? 100 : Math.max(0, Math.min(100, it.pct || 0));
      rows.push({ key: `${s.id}:${k}`, name: it.n, pct: p, st: p >= 100 ? "ok" : run && p > 0 ? "cur" : st === "ok" ? "ok" : "wait" });
    });
    else rows.push({ key: s.id, name: run && s.action === "download" && !(s.pct > 1) ? "Смотрю, что по ссылке…" : s.label,
      pct: done ? 100 : Math.max(0, Math.min(100, s.pct || 0)), st });
  });
  return rows;
}
function descOf(t, title) {
  const words = String(t.text || "").replace(/https?:\/\/\S+/g, "").replace(/\s+/g, " ").trim();
  const fm = (t.plan.find(s => s.action === "download")?.params || {}).first_min;
  const parts = [];
  if (words && words.toLowerCase() !== String(title).toLowerCase()) parts.push(words);
  if (fm && !/перв/i.test(words)) parts.push(`Только первые ${fm} мин каждого исходника`);
  return parts.join(" · ");
}
function slimUpdate(c, t) {
  const el = c.el;
  const title = t.project || nameOf(t);
  el.querySelector(".vname").textContent = title;
  el.querySelector(".vname").title = t.text || "";
  const live = ["running", "waiting_render", "planning"].includes(t.state);
  ["done", "error", "waiting", "parsing", "paused"].forEach(k => el.classList.remove(k));
  if (t.state === "done") el.classList.add("done");
  if (t.state === "error") el.classList.add("error");
  if (t.state === "waiting_render" || t.auto_run) el.classList.add("waiting");
  if (t.state === "planning") el.classList.add("parsing");
  if (t.state === "cancelled") el.classList.add("paused");
  const ov = t.state === "done" ? 100 : Math.max(0, Math.min(100, t.pct || 0));
  el.querySelector(".vsum .bar > i").style.width = ov.toFixed(1) + "%";
  el.querySelector(".vsum .vpct").textContent = ov < 10 && ov > 0 ? ov.toFixed(1) + "%" : Math.floor(ov) + "%";
  const p = el.querySelector(".vpath");
  p.textContent = short(t.out_dir); p.title = "Открыть в Finder";
  const d = descOf(t, title);
  el.querySelector(".tdesc").textContent = d;
  el.querySelector(".tdesc").classList.toggle("hidden", !d);
  // stop under the ×: a square while it works, ▶ to continue after a stop / an error
  const sb = el.querySelector(".tstop");
  const canGo = ["cancelled", "error"].includes(t.state) || (t.state === "ready" && t.plan.length);
  sb.innerHTML = live ? I.stop : PLAY;
  sb.title = live ? "Остановить" : t.state === "ready" ? "Запустить" : "Продолжить";
  sb.dataset.a = live ? "stop" : t.state === "ready" ? "run" : "retry";
  sb.classList.toggle("off", !live && !canGo);
  el.querySelector(".vfolder").classList.toggle("off", !t.out_exists);
  // lines
  const rows = slimRows(t), key = rows.map(r => r.key + "=" + r.name).join("|");
  const box = el.querySelector(".vstages");
  if (box.dataset.k !== key) {
    box.dataset.k = key;
    box.innerHTML = rows.map(r => `<div class="vst" data-k="${esc(r.key)}"><span class="vsn"><i class="vck">${I.ok}</i><span class="tnm" title="${esc(r.name)}">${esc(r.name)}</span></span>
      <div class="bar"><i></i></div><span class="vpct"></span></div>`).join("");
  }
  rows.forEach(r => {
    const row = box.querySelector(`.vst[data-k="${CSS.escape(r.key)}"]`); if (!row) return;
    row.className = "vst " + r.st;
    row.querySelector(".bar > i").style.width = r.pct.toFixed(1) + "%";
    row.querySelector(".vpct").textContent = r.pct >= 100 ? "100%" : r.pct > 0 && r.pct < 10 ? r.pct.toFixed(1) + "%" : Math.floor(r.pct) + "%";
  });
  // one quiet line: what is happening now / the error / what it waits for
  const runSt = t.plan.find(s => s.status === "running");
  let note = "", kind = "";
  if (t.state === "planning") note = "Разбираю задачу…";
  else if (t.state === "error") { note = t.error || "Ошибка"; kind = "err"; }
  else if (t.state === "cancelled") note = "Остановлено · всё скачанное сохранено";
  else if (t.state === "waiting_render") note = t.msg || "Жду конца рендера";
  else if (t.state === "done") note = "Готово";
  else if (t.state === "ready") note = [t.question, ...(t.notes || [])].filter(Boolean).join(" · ");
  else if (runSt) note = runSt.msg && !/^Скачиваю…$/.test(runSt.msg) ? runSt.msg : (t.eta ? "Осталось ≈ " + VG.fmtClock(t.eta) : "");
  const n = el.querySelector(".vnote");
  n.textContent = note; n.className = "vnote" + (kind ? " " + kind : "");
  // requirement cards (a model to download / sign in) — only when the task really waits for one
  const rq = (t.needs || []).filter(x => !x.met).length ? reqHtml(t) : "";
  const rbox = el.querySelector(".treqs");
  if (rbox.dataset.h !== rq) { rbox.dataset.h = rq; rbox.innerHTML = rq; }
  c.t = t;
}
function delDialog(id) {
  const t = cards.get(id)?.t; if (!t) return;
  G("tdlg")?.remove();
  const live = ["running", "waiting_render", "planning"].includes(t.state);
  const m = document.createElement("div"); m.id = "tdlg"; m.className = "tdlg";
  m.innerHTML = `<div class="tdlg-box"><b>Удалить «${esc(t.project || nameOf(t))}»?</b>
    <p>${live ? "Задача ещё идёт — остановлю её." : ""} Можно убрать только задачу или вместе со всем, что она скачала и сделала.</p>
    <div class="tdlg-b"><button class="btn" data-d="no">Отмена</button><button class="btn" data-d="task">Удалить задачу</button>
    <button class="btn danger" data-d="files">Удалить с исходниками</button></div></div>`;
  document.body.appendChild(m);
  requestAnimationFrame(() => m.classList.add("on"));
  const close = () => { m.classList.remove("on"); setTimeout(() => m.remove(), 200); document.removeEventListener("keydown", esc_); };
  const esc_ = (e) => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", esc_);
  m.onclick = (e) => {
    const d = e.target.closest("[data-d]")?.dataset.d;
    if (!d && e.target !== m) return;
    close();
    if (!d || d === "no") return;
    const c = cards.get(id);
    if (c) { c.el.classList.add("leaving"); setTimeout(() => { c.el.remove(); cards.delete(id); VG.modes.ve.layout?.(); }, 320); }
    post(id, "delete", { files: d === "files" });
  };
}

function render(tasks, box) {
  const ids = new Set(tasks.map(t => t.id));
  for (const [id, c] of cards) if (!ids.has(id)) { c.el.remove(); cards.delete(id); }
  tasks.forEach(t => {
    let c = cards.get(t.id);
    const slim = isSlim(t);
    if (c && c.slim !== slim) { const old = c.el; c = { el: slim ? slimSkeleton(t) : skeleton(t), sig: "", slim }; old.replaceWith(c.el); cards.set(t.id, c); }
    if (!c) { c = { el: slim ? slimSkeleton(t) : skeleton(t), sig: "", slim }; cards.set(t.id, c); box.prepend(c.el); box.scrollTo({ top: 0, behavior: "smooth" }); }
    if (slim) { slimUpdate(c, t); return; }
    update(c, t);
    if (isUps(t) && t.state === "ready" && !sceneSeen.has(t.id) && (t.plan[0].suggest || []).length && !G("ups-scene")) openScene(t);
  });
}

/* ---------- actions ---------- */
async function post(id, action, b) {
  const r = await api(`/api/task/${encodeURIComponent(id)}/${action}`, b || {});
  if (r && r.ok === false) {
    if (r.need === "render") {
      if (confirm(`${r.error}\n\nОК — запустить сейчас (рендер станет медленнее)\nОтмена — поставить в очередь и начать сам после рендера`)) return post(id, "run", { ...(b || {}), allow_render: true });
      return post(id, "run", { ...(b || {}), queue: true });
    }
    if (r.need === "requirements") {
      toast(r.error || "Сначала подключи то, что нужно — карточка в задаче");
      VG.modes.ve.refresh?.();
      return r;
    }
    if (r.need === "ask") {
      if (confirm(`${r.error}\n\nВыполнить этот шаг?`)) return post(id, "run", { ...(b || {}), allow_ask: true });
      return r;
    }
    toast(r.error || "Не получилось");
  }
  VG.modes.ve.refresh?.();
  return r;
}
function planOf(id) { return (cards.get(id)?.t?.plan || []).map(s => ({ id: s.id, action: s.action, params: { ...s.params }, why: s.why, status: s.status, outputs: s.outputs, media: s.media, reports: s.reports })); }
async function onClick(id, e) {
  const b = e.target.closest("[data-a]"); if (!b || b.tagName === "SELECT") return;
  const a = b.dataset.a, c = cards.get(id), t = c?.t; if (!t) return;
  e.stopPropagation();
  if (["up", "down", "rm"].includes(a)) {
    const sid = b.closest(".tstep").dataset.sid, plan = planOf(id), i = plan.findIndex(s => s.id === sid);
    if (a === "rm") plan.splice(i, 1);
    else { const j = a === "up" ? i - 1 : i + 1; if (j < 0 || j >= plan.length) return; [plan[i], plan[j]] = [plan[j], plan[i]]; }
    return post(id, "update", { plan });
  }
  if (a === "pickout") {
    const w = window.pywebview?.api; if (!w) { toast("Выбор папки работает в приложении"); return; }
    const p = await w.pick_folder(t.beside ? t.out_dir : t.out_dir.replace(/[\\/][^\\/]+$/, "")); if (p) post(id, "update", { out_dir: p });
    return;
  }
  if (a === "openout") return post(id, "open");
  if (a === "fold") { if (c.slim) return toggleOpen(id); c.el.classList.toggle("open"); if (c.el.classList.contains("open")) open.add(id); else open.delete(id); return; }
  if (a === "del") return delDialog(id);
  if (a === "stop") return post(id, "cancel");
  if (a === "edit") {
    edits.has(id) ? edits.delete(id) : edits.add(id);
    c.sig = ""; update(c, t); return;
  }
  if (a === "ups_scene") return openScene(t);
  if (a === "ups_again") { await post(id, "restart"); sceneSeen.delete(id); return; }
  if (a === "reveal") return post(id, "reveal", { path: b.dataset.p });
  if (a === "openfile") return post(id, "openfile", { path: b.dataset.p });
  if (a === "install") {
    b.disabled = true;
    return post(id, "install", { parts: (b.dataset.parts || "").split(",").filter(Boolean) });
  }
  if (a === "engine") return post(id, "engine", { engine: b.dataset.e });
  if (a === "login") { toast("Открою вход в терминале — войди в браузере и вернись сюда"); return post(id, "login", { who: b.dataset.who }); }
  if (a === "dismiss") {
    if (["running", "waiting_render"].includes(t.state) && !confirm("Задача выполняется. Остановить и убрать карточку? Готовые файлы останутся.")) return;
    c.el.classList.add("leaving"); setTimeout(() => { c.el.remove(); cards.delete(id); VG.modes.ve.layout?.(); }, 320);
    return post(id, "dismiss");
  }
  if (a === "run") return post(id, "run", { plan: planOf(id) });
  if (a === "restart" && t.state === "done" && !confirm("Сделать заново? Результаты пойдут в новую папку, старые останутся.")) return;
  return post(id, a);
}
async function onChange(id, e) {
  const el = e.target, t = cards.get(id)?.t; if (!t) return;
  if (el.dataset.a === "add") {
    if (!el.value) return;
    const plan = planOf(id); plan.push({ action: el.value, params: {} });
    return post(id, "update", { plan });
  }
  if (el.dataset.a === "engine") { el.blur(); return post(id, "engine", { engine: el.value }); }
  if (el.dataset.a === "replan") {
    const brain = el.value; if (!brain) return;
    if (brain === "local_load" && !confirm("Загрузить gpt-oss-20b (~13 ГБ памяти) только чтобы составить план? Выгружу сам через 10 минут простоя.")) { el.value = ""; return; }
    await api("/api/task/plan", { id, text: t.text, inputs: t.inputs, brain });
    VG.modes.ve.refresh?.();
    return;
  }
  if (el.dataset.pf) {                                // a per-file upscale setting
    const sid = el.closest(".tstep").dataset.sid, plan = planOf(id), s = plan.find(x => x.id === sid);
    const files = s.params.files = { ...(s.params.files || {}) };
    const f = files[el.dataset.pf] = { ...(files[el.dataset.pf] || {}) };
    f[el.dataset.k] = el.dataset.t === "notbool" ? !el.checked : readField(el);
    el.blur();
    return post(id, "update", { plan });
  }
  if (el.dataset.k) {
    const sid = el.closest(".tstep").dataset.sid, plan = planOf(id), s = plan.find(x => x.id === sid);
    s.params[el.dataset.k] = readField(el);
    el.blur();
    return post(id, "update", { plan });
  }
}

VG.veTasks = {
  render, addInputs, plusMenu, loadCatalog,
  inputs: () => inputs.slice(),
  clearInputs() { inputs = []; chips(); },
  count: () => cards.size,
  busy: (tasks) => (tasks || []).some(t => ["planning", "running", "waiting_render"].includes(t.state) ||
    (t.needs || []).some(c => c.state === "running" || (c.downloads || []).some(d => d.state === "running"))),
};
})();
