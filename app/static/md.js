/* VG.md(text) — a tiny, safe Markdown renderer for chat replies (Local AI and Claude Code). No dependencies, no CDN.
   Safety: the whole text is HTML-escaped FIRST; only our own tags are added afterwards, and links are limited to
   http(s)/mailto. Streaming-friendly: an unclosed ``` fence renders the rest as code, so partial text never breaks.
   Supports: # headings, **bold** __bold__, *italic* _italic_, ~~strike~~, `code`, ``` fenced code ``` (+ copy button),
   - / * / + and 1. lists (nested by indent), > quotes, | tables |, ---, [links](https://…), bare URLs and
   [files](folder/name.md): a.md-f, opened by the page in VG's own viewer (cc.js). */
(() => {
const esc = (s) => s.replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function inline(s) {                       // s is already escaped
  const keep = [];
  const stash = (html) => `\u0000${keep.push(html) - 1}\u0000`;
  const back = (t) => t.replace(/\u0000(\d+)\u0000/g, (_, i) => keep[+i]);      // also `code` inside a link's text
  s = s.replace(/`([^`\n]+)`/g, (_, c) => stash(`<code>${c}</code>`));
  s = s.replace(/\[([^\]\n]+)\]\(((?:https?:\/\/|mailto:)[^\s)]+)\)/g, (_, t, u) => stash(`<a href="${u}" class="md-a" target="_blank" rel="noopener noreferrer">${back(t)}</a>`));
  s = s.replace(/\[([^\]\n]+)\]\(((?:[^()\n]|\([^()\n]*\))+)\)/g, (all, t, u) => {      // a file on this computer (2026-12-26: it stayed raw text)
    const f = u.trim().replace(/^&lt;(.*)&gt;$/, "$1");
    if (/^(?!file:)[a-z][a-z0-9+.-]+:/i.test(f) || !/\.[\p{L}\p{N}]{1,8}(?:[:#][\w:-]*)?$/u.test(f) || f.includes("\u0000")) return all;
    return stash(`<a href="#" class="md-f" data-f="${f}" title="${f}">${back(t)}</a>`);
  });
  s = s.replace(/(^|[\s(])((?:https?:\/\/)[^\s<)]+[^\s<).,;:!?'"])/g, (_, p, u) => p + stash(`<a href="${u}" class="md-a" target="_blank" rel="noopener noreferrer">${u}</a>`));
  s = s.replace(/\*\*(?=\S)([\s\S]*?\S)\*\*/g, "<strong>$1</strong>").replace(/__(?=\S)([\s\S]*?\S)__/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^*\w])\*(?=\S)([^*\n]*?\S)\*(?!\*)/g, "$1<em>$2</em>").replace(/(^|[^_\p{L}\p{N}])_(?=\S)([^_\n]*?\S)_(?![_\p{L}\p{N}])/gu, "$1<em>$2</em>");
  s = s.replace(/~~(?=\S)([^~\n]*?\S)~~/g, "<del>$1</del>");
  return back(s);
}

const cells = (row) => row.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim());
const isSep = (row) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(row);

function blocks(lines) {
  let out = "", i = 0;
  while (i < lines.length) {
    const ln = lines[i];
    if (!ln.trim()) { i++; continue; }
    let m;
    if ((m = ln.match(/^\u0001(\d+)\u0001$/))) { out += CODE[+m[1]]; i++; continue; }
    if ((m = ln.match(/^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/))) { const n = Math.min(6, m[1].length + 2); out += `<h${n}>${inline(m[2])}</h${n}>`; i++; continue; }
    if (/^\s{0,3}([-*_])(\s*\1){2,}\s*$/.test(ln)) { out += "<hr>"; i++; continue; }
    if (/^\s{0,3}&gt;/.test(ln)) {
      const q = []; while (i < lines.length && /^\s{0,3}&gt;/.test(lines[i])) q.push(lines[i++].replace(/^\s{0,3}&gt;\s?/, ""));
      out += `<blockquote>${blocks(q)}</blockquote>`; continue;
    }
    if (ln.includes("|") && i + 1 < lines.length && isSep(lines[i + 1])) {
      const head = cells(ln); i += 2; const rows = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) rows.push(cells(lines[i++]));
      out += `<div class="md-tw"><table><thead><tr>${head.map(c => `<th>${inline(c)}</th>`).join("")}</tr></thead><tbody>`
        + rows.map(r => `<tr>${head.map((_, k) => `<td${/\S{24,}/.test(r[k] || "") ? ' class="brk"' : ""}>${inline(r[k] || "")}</td>`).join("")}</tr>`).join("") + "</tbody></table></div>";
      continue;
    }
    if (/^\s*([-*+]|\d+[.)])\s+/.test(ln)) {
      const items = [], ord = /^\s*\d+[.)]\s/.test(ln), base = ln.match(/^\s*/)[0].length;
      while (i < lines.length) {
        const l = lines[i], lead = l.match(/^\s*/)[0].length;
        const isItem = /^\s*([-*+]|\d+[.)])\s+/.test(l);
        if (isItem && lead <= base && /^\s*\d+[.)]\s/.test(l) !== ord) break;     // ul → ol: a new list
        if (!(isItem || (/^\s{2,}\S/.test(l) && items.length))) break;
        items.push(lines[i++]);
      }
      out += list(items); continue;
    }
    const p = [];
    while (i < lines.length && lines[i].trim() && !/^\s{0,3}(#{1,6}\s|&gt;|([-*+]|\d+[.)])\s+|\u0001)/.test(lines[i])
           && !(lines[i].includes("|") && i + 1 < lines.length && isSep(lines[i + 1]))) p.push(lines[i++]);
    if (!p.length) p.push(lines[i++]);
    out += `<p>${p.map(inline).join("<br>")}</p>`;
  }
  return out;
}

function list(items) {                     // nested by indentation
  const ind = (s) => s.match(/^\s*/)[0].replace(/\t/g, "    ").length;
  const base = ind(items[0]);
  const ordered = /^\s*\d+[.)]/.test(items[0]);
  const start = ordered ? parseInt(items[0].trim(), 10) : 1;
  let html = ordered ? `<ol${start !== 1 ? ` start="${start}"` : ""}>` : "<ul>", i = 0;
  while (i < items.length) {
    const m = items[i].match(/^\s*(?:[-*+]|\d+[.)])\s+(.*)$/);
    let body = inline(m ? m[1] : items[i].trim()); i++;
    const sub = [];
    while (i < items.length && ind(items[i]) > base) sub.push(items[i++]);
    if (sub.length) body += /^\s*([-*+]|\d+[.)])\s+/.test(sub[0]) ? list(sub) : "<br>" + sub.map(x => inline(x.trim())).join("<br>");
    html += `<li>${body}</li>`;
  }
  return html + (ordered ? "</ol>" : "</ul>");
}

let CODE = [];
function md(text) {
  CODE = [];
  let s = esc(String(text || "")).replace(/\r\n?/g, "\n");
  s = s.replace(/(^|\n) {0,3}```([\w+#.-]*)[^\n]*(?:\n([\s\S]*?))?(?:\n {0,3}```[ \t]*(?=\n|$)|$)/g, (_, pre, lang, code = "") =>
    pre + `\u0001${CODE.push(`<div class="md-code"><div class="md-ch"><span>${lang || "код"}</span><button class="md-copy" type="button">Копировать</button></div><pre><code>${code}</code></pre></div>`) - 1}\u0001`);
  s = s.replace(/\u0001(\d+)\u0001/g, "\n\u0001$1\u0001\n");
  return `<div class="md">${blocks(s.split("\n"))}</div>`;
}

document.addEventListener("click", (e) => {
  const b = e.target.closest(".md-copy");
  if (b) {
    const t = b.closest(".md-code").querySelector("code").textContent;
    if (window.pywebview?.api?.copy) window.pywebview.api.copy(t); else navigator.clipboard?.writeText(t);
    b.textContent = "Скопировано"; setTimeout(() => (b.textContent = "Копировать"), 1400);
    return;
  }
  const a = e.target.closest("a.md-a");
  if (a && window.pywebview?.api?.open_url) { e.preventDefault(); window.pywebview.api.open_url(a.href); }
});

(window.VG = window.VG || {}).md = md;
})();
