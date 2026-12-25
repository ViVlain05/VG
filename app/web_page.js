// Runs inside a browser tab of VG, in WebKit's separate script world (the site can't see or change it): what Claude reads
// and touches on a page. app/web_hands.py calls it as an async function body with {op, a}; the answer is a JSON string.
const W = window;
W.__vg = W.__vg || { refs: new Map(), ids: new WeakMap(), n: 0 };
const M = W.__vg;
const clean = (s, n = 300) => String(s || "").replace(/\s+/g, " ").trim().slice(0, n);
const SECRET = (el) => el.type === "password" || /^(cc-|one-time-code|current-password|new-password)/i.test(el.autocomplete || el.getAttribute?.("autocomplete") || "")
  || /card.?number|cardnum|cvv|cvc|one.?time|otp|passw/i.test(`${el.name || ""} ${el.id || ""}`);
const seen = (el) => {
  const st = W.getComputedStyle(el);
  if (st.display === "none" || st.visibility === "hidden" || el.getAttribute("aria-hidden") === "true") return false;
  return st.display === "contents" || el.getClientRects().length > 0;
};
const ref = (el) => {
  let i = M.ids.get(el);
  if (!i) { i = ++M.n; M.ids.set(el, i); M.refs.set(i, new WeakRef(el)); }
  return i;
};
const get = (n) => { const el = M.refs.get(+n)?.deref(); return el && el.isConnected ? el : null; };
const label = (el) => clean(el.getAttribute("aria-label") || el.labels?.[0]?.innerText || el.placeholder || el.innerText || el.value && /^(submit|button|reset)$/.test(el.type) && el.value
  || el.title || el.querySelector?.("img[alt]")?.alt || el.querySelector?.("svg title")?.textContent || el.name, 160);
const ROLE = /^(button|link|tab|menuitem|menuitemradio|menuitemcheckbox|checkbox|radio|switch|option|combobox|textbox|searchbox)$/;

function kind(el) {
  const t = el.tagName, r = el.getAttribute("role") || "";
  if (t === "A" && el.href) return "ссылка";
  if (t === "BUTTON" || t === "SUMMARY" || t === "INPUT" && /^(submit|button|reset|image)$/.test(el.type)) return "кнопка";
  if (t === "SELECT") return "список";
  if (t === "INPUT" && /^(checkbox|radio)$/.test(el.type)) return "галочка";
  if (t === "INPUT" && el.type === "file") return "выбор файла";
  if (t === "INPUT" || t === "TEXTAREA" || el.isContentEditable && !el.parentElement?.isContentEditable) return "поле";
  if (ROLE.test(r)) return { link: "ссылка", textbox: "поле", searchbox: "поле", combobox: "поле" }[r] || (r === "button" ? "кнопка" : r);
  if (el.onclick || el.tabIndex >= 0 && el.hasAttribute("tabindex") && W.getComputedStyle(el).cursor === "pointer") return "кнопка";
  return "";
}

function read() {
  const out = [];
  let line = "", login = false;
  const flush = () => { const s = clean(line, 4000); if (s) out.push(s); line = ""; };
  const walk = (node) => {
    if (node.nodeType === 3) { line += node.nodeValue; return; }
    if (node.nodeType !== 1) { if (node.nodeType === 11) node.childNodes.forEach(walk); return; }
    const el = node, t = el.tagName;
    if (/^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|HEAD|META|LINK)$/.test(t) || !seen(el)) return;
    const k = kind(el);
    if (k) {
      flush();
      let s = `[${ref(el)}] ${k} «${label(el)}»`;
      if (k === "ссылка") { const h = el.href || ""; if (/^https?:/.test(h)) s += " → " + (h.length > 160 ? h.slice(0, 160) + "…" : h); }
      if (k === "поле" || k === "список") {
        if (el.type === "password") login = true;
        const v = t === "SELECT" ? el.selectedOptions?.[0]?.text : el.isContentEditable ? el.innerText : el.value;
        s += SECRET(el) ? (v ? " = (скрыто)" : " (вводит только пользователь)") : v ? ` = «${clean(v, 200)}»` : "";
        if (t === "SELECT") s += " варианты: " + clean([...el.options].slice(0, 30).map(o => o.text.trim()).join(" | "), 500);
      }
      if (k === "галочка") s += el.checked ? " (стоит)" : " (нет)";
      if (el.disabled || el.getAttribute("aria-disabled") === "true") s += " (неактивно)";
      out.push(s);
      return;
    }
    if (t === "IFRAME") {
      flush();
      let d = null;
      try { d = el.contentDocument; } catch {}
      if (d?.body) walk(d.body); else out.push(`(вставка с другого сайта: ${clean(el.src, 120)})`);
      return;
    }
    if (t === "IMG") { if (clean(el.alt)) line += ` (картинка: ${clean(el.alt, 120)}) `; return; }
    if (t === "BR") { flush(); return; }
    const block = !/^(inline|contents)/.test(W.getComputedStyle(el).display);
    if (block) flush();
    if (/^H[1-6]$/.test(t)) line += "#".repeat(+t[1]) + " ";
    if (t === "LI") line += "• ";
    if (el.shadowRoot) walk(el.shadowRoot);
    el.childNodes.forEach(walk);
    if (t === "TD" || t === "TH") line += " | "; else if (block) flush();
  };
  if (document.body) walk(document.body);
  flush();
  return { url: location.href, title: document.title, text: out.join("\n"), login,
    at: Math.round(W.scrollY), high: document.documentElement.scrollHeight, view: W.innerHeight };
}

function mark(x, y) {                         // the person sees where Claude pressed
  const d = document.createElement("div");
  d.style.cssText = `position:fixed;left:${x - 18}px;top:${y - 18}px;width:36px;height:36px;border-radius:50%;border:3px solid #ff7a3d;box-shadow:0 0 18px rgba(255,122,61,.6);pointer-events:none;z-index:2147483647;`;
  document.documentElement.appendChild(d);
  d.animate([{ transform: "scale(.4)", opacity: 1 }, { transform: "scale(1.25)", opacity: 0 }], { duration: 700, easing: "ease-out" }).onfinish = () => d.remove();
  setTimeout(() => d.remove(), 1500);
}

const gone = { error: "Этого элемента уже нет на странице: вызови read ещё раз" };

if (op === "read") return JSON.stringify(read());
if (op === "spot") {                          // where to press; the real mouse press comes from VG
  const el = get(a.ref);
  if (!el) return JSON.stringify(gone);
  if (el.type === "file") return JSON.stringify({ error: "Файл выбирает только пользователь: вызови ask_user" });
  if (el.tagName === "SELECT") return JSON.stringify({ error: "Это список: выбери пункт через type" });
  el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
  await new Promise(r => setTimeout(r, 60));
  const r = [...el.getClientRects()].find(q => q.width > 0 && q.height > 0) || el.getBoundingClientRect();
  const x = r.left + r.width / 2, y = r.top + r.height / 2, top = el.ownerDocument === document ? document.elementFromPoint(x, y) : null;
  const free = !!top && (top === el || el.contains(top) || top.contains(el) && top !== document.body && top !== document.documentElement || !!top.shadowRoot);
  mark(x, y);
  return JSON.stringify({ x, y, free, what: label(el) });
}
if (op === "press") {                         // the same without a mouse: the tab is not on screen, or something covers it
  const el = get(a.ref);
  if (!el) return JSON.stringify(gone);
  const o = { bubbles: true, cancelable: true, composed: true, view: W, button: 0 };
  for (const n of ["pointerdown", "mousedown", "pointerup", "mouseup"]) el.dispatchEvent(new (n[0] === "p" ? PointerEvent : MouseEvent)(n, o));
  el.click();
  return JSON.stringify({ ok: true });
}
if (op === "type") {
  const el = get(a.ref), text = String(a.text ?? "");
  if (!el) return JSON.stringify(gone);
  if (SECRET(el)) return JSON.stringify({ error: "Пароли, коды и данные карт вводит только пользователь: вызови ask_user" });
  el.scrollIntoView({ block: "center", behavior: "instant" });
  if (el.tagName === "SELECT") {
    const low = clean(text).toLowerCase(), all = [...el.options];
    const o = all.find(q => clean(q.text).toLowerCase() === low || q.value === text) || all.find(q => clean(q.text).toLowerCase().includes(low));
    if (!o) return JSON.stringify({ error: "Нет такого пункта. Есть: " + all.slice(0, 40).map(q => q.text.trim()).join(" | ") });
    el.value = o.value;
    el.dispatchEvent(new Event("input", { bubbles: true })); el.dispatchEvent(new Event("change", { bubbles: true }));
    return JSON.stringify({ ok: true, value: o.text.trim() });
  }
  const box = el.matches("input, textarea") || el.isContentEditable ? el : el.querySelector("input, textarea, [contenteditable=true]");
  if (!box) return JSON.stringify({ error: "Это не поле ввода" });
  if (SECRET(box)) return JSON.stringify({ error: "Пароли, коды и данные карт вводит только пользователь: вызови ask_user" });
  box.focus();
  if (box.isContentEditable) { const g = W.getSelection(); g.selectAllChildren(box); } else box.select?.();
  const has = () => box.isContentEditable ? box.innerText : box.value;
  const done = text ? document.execCommand("insertText", false, text) : document.execCommand("delete");
  if (!box.isContentEditable && (!done || has() !== text)) {       // number / date fields and pages that refuse it
    Object.getOwnPropertyDescriptor(box.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype, "value").set.call(box, text);
    box.dispatchEvent(new Event("input", { bubbles: true }));
  }
  if (!a.submit) box.dispatchEvent(new Event("change", { bubbles: true }));
  return JSON.stringify({ ok: true, value: clean(has(), 200) });
}
if (op === "key") {
  const key = String(a.key), el = document.activeElement || document.body;
  const code = { Enter: 13, Escape: 27, Tab: 9, ArrowDown: 40, ArrowUp: 38, ArrowLeft: 37, ArrowRight: 39, PageDown: 34, PageUp: 33 }[key];
  if (!code) return JSON.stringify({ error: "Можно: Enter, Escape, Tab, стрелки, PageDown, PageUp" });
  const o = { key, code: key, keyCode: code, which: code, bubbles: true, cancelable: true, composed: true };
  const go = el.dispatchEvent(new KeyboardEvent("keydown", o)) && (key !== "Enter" || el.dispatchEvent(new KeyboardEvent("keypress", o)));
  el.dispatchEvent(new KeyboardEvent("keyup", o));
  if (go && key === "Enter") {
    if (el.form && el.tagName !== "TEXTAREA") el.form.requestSubmit(); else if (el.matches("a, button, summary")) el.click();
  }
  if (go && /^Page/.test(key)) W.scrollBy(0, (key === "PageDown" ? .85 : -.85) * W.innerHeight);
  return JSON.stringify({ ok: true });
}
if (op === "scroll") {
  const big = [document.scrollingElement, ...document.querySelectorAll("main, [role=main], div, section")].filter(e => e && e.scrollHeight > e.clientHeight + 40
    && e.clientHeight > W.innerHeight * .5 && (e === document.scrollingElement || /auto|scroll/.test(W.getComputedStyle(e).overflowY)));
  const e = big[0] === document.scrollingElement || !big.length ? document.scrollingElement : big[0];
  const h = e === document.scrollingElement ? W.innerHeight : e.clientHeight;
  if (a.to === "top") e.scrollTop = 0; else if (a.to === "bottom") e.scrollTop = e.scrollHeight; else e.scrollTop += (a.to === "up" ? -.85 : .85) * h;
  await new Promise(r => setTimeout(r, 250));
  return JSON.stringify({ ok: true, at: Math.round(e.scrollTop), high: e.scrollHeight, view: h });
}
return JSON.stringify({ error: "op" });
