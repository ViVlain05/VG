// VG in Figma — the main thread: reads the selection, runs the AI's code in the open file, keeps the bar at the bottom.
// Plain ES2017 on purpose: Figma's plugin sandbox is picky about newer syntax.
var W = 560, H = 132, TITLE = 44, GAP = 76;      // GAP: clear of Figma's own bottom toolbar
var curH = H;

function place(h) {
  var b = figma.viewport.bounds, z = figma.viewport.zoom;
  return { x: b.x + (b.width - W / z) / 2, y: b.y + b.height - (h + TITLE + GAP) / z };
}

figma.showUI(__html__, { width: W, height: H, title: 'VG', themeColors: true, position: place(H) });
try { figma.root.setRelaunchData({ open: 'Спросить ИИ в этом файле' }); } catch (e) { /* view-only file */ }

// grow upwards: the bottom edge stays where it is, also after the user has dragged the window
function resize(h) {
  h = Math.max(80, Math.min(560, Math.round(h)));
  if (h === curH) return;
  var pos = null;
  try { pos = figma.ui.getPosition().canvasSpace; } catch (e) { pos = null; }
  figma.ui.resize(W, h);
  if (pos) figma.ui.reposition(pos.x, pos.y + (curH - h) / figma.viewport.zoom);
  curH = h;
}

// ---------------------------------------------------------------- what the AI sees
function hex(c) {
  function p(v) { var s = Math.round(v * 255).toString(16); return s.length < 2 ? '0' + s : s; }
  return '#' + p(c.r) + p(c.g) + p(c.b);
}
function paints(list) {
  if (!Array.isArray(list)) return 'mixed';
  return list.filter(function (p) { return p.visible !== false; }).map(function (p) {
    return p.type === 'SOLID' ? hex(p.color) + (p.opacity !== undefined && p.opacity < 1 ? '/' + Math.round(p.opacity * 100) + '%' : '') : p.type;
  }).join(' ');
}
function line(n) {
  var s = n.type + ' "' + String(n.name).slice(0, 60) + '" id=' + n.id;
  if ('width' in n) s += ' ' + Math.round(n.x) + ',' + Math.round(n.y) + ' ' + Math.round(n.width) + 'x' + Math.round(n.height);
  if (n.visible === false) s += ' hidden';
  if ('fills' in n) { var f = paints(n.fills); if (f) s += ' fill=' + f; }
  if ('strokes' in n && n.strokes.length) s += ' stroke=' + paints(n.strokes);
  if ('cornerRadius' in n && n.cornerRadius) s += ' r=' + (n.cornerRadius === figma.mixed ? 'mixed' : n.cornerRadius);
  if ('layoutMode' in n && n.layoutMode !== 'NONE') s += ' auto=' + n.layoutMode + ' gap=' + n.itemSpacing + ' pad=' + [n.paddingTop, n.paddingRight, n.paddingBottom, n.paddingLeft].join('/');
  if (n.type === 'TEXT') {
    var fn = n.fontName === figma.mixed ? 'mixed' : n.fontName.family + ' ' + n.fontName.style;
    s += ' font=' + fn + ' ' + (n.fontSize === figma.mixed ? 'mixed' : n.fontSize) + ' text=' + JSON.stringify(n.characters.slice(0, 160));
  }
  return s;
}
function tree(nodes, max) {
  var out = [], left = max;
  function walk(n, d) {
    if (left <= 0) return;
    left--;
    out.push(new Array(d + 1).join('  ') + line(n));
    if ('children' in n && d < 6 && n.type !== 'INSTANCE') for (var i = 0; i < n.children.length; i++) walk(n.children[i], d + 1);
  }
  for (var i = 0; i < nodes.length; i++) walk(nodes[i], 0);
  if (left <= 0) out.push('… (дальше обрезано, остальное читай кодом)');
  return out.join('\n');
}
async function shot(n) {
  if (!n || typeof n.exportAsync !== 'function' || !n.width) return null;
  var side = Math.max(n.width, n.height);
  var o = { format: 'PNG' };
  if (side > 1400) o.constraint = { type: n.width >= n.height ? 'WIDTH' : 'HEIGHT', value: 1400 };
  try { return figma.base64Encode(await n.exportAsync(o)); } catch (e) { return null; }
}
async function context() {
  var sel = figma.currentPage.selection, c = figma.viewport.center;
  var t = 'Файл "' + figma.root.name + '", страница "' + figma.currentPage.name + '". Центр экрана: ' + Math.round(c.x) + ',' + Math.round(c.y) + '.\n';
  if (sel.length) t += 'Выделено (' + sel.length + '):\n' + tree(sel, 140);
  else {
    var top = figma.currentPage.children;
    t += 'Ничего не выделено. На странице (' + top.length + '):\n' + top.slice(0, 60).map(line).join('\n');
  }
  return { context: t, image: sel.length === 1 ? await shot(sel[0]) : null };
}
function selection() {
  var s = figma.currentPage.selection;
  figma.ui.postMessage({ type: 'sel', n: s.length, name: s.length ? String(s[0].name).slice(0, 40) : '' });
}
figma.on('selectionchange', selection);
figma.on('currentpagechange', selection);

// ---------------------------------------------------------------- running the AI's code
function text(v) {
  if (typeof v === 'string') return v;
  try {
    var s = JSON.stringify(v, function (k, x) {
      if (typeof x === 'symbol') return 'mixed';
      return x && typeof x === 'object' && typeof x.id === 'string' && typeof x.type === 'string' && 'removed' in x
        ? { id: x.id, type: x.type, name: x.name } : x;
    });
    return s === undefined ? String(v) : s;
  } catch (e) { return String(v); }
}
async function run(code) {
  var logs = [], node = null;
  function log() { logs.push(Array.prototype.map.call(arguments, text).join(' ')); }
  function show(n) { node = n; }
  if (/figma\s*\.\s*(closePlugin|showUI|ui)\b|\bfetch\s*\(/.test(code)) return { ok: false, result: 'Ошибка: closePlugin, showUI, ui и fetch здесь нельзя' };
  if (figma.commitUndo) figma.commitUndo();             // so that ⌘Z takes back exactly this step
  var ok = true, res;
  try {
    var fn = (0, eval)('(async function (figma, log, show) {\n' + code + '\n})');
    res = 'OK: ' + text(await fn(figma, log, show));
  } catch (e) {
    ok = false;
    res = 'Ошибка: ' + (e && e.message ? e.message : String(e)) + '\nЧасть кода до ошибки могла уже выполниться — проверь.';
  }
  if (figma.commitUndo) figma.commitUndo();
  if (logs.length) res += '\nlog:\n' + logs.join('\n').slice(0, 6000);
  return { ok: ok, result: res, image: node && !node.removed ? await shot(node) : null };
}

// the spare way to VG: newer Chromium may refuse localhost to a sandboxed window, this thread's fetch is Figma's own
async function http(m) {
  try {
    var o = { method: m.method, headers: m.headers };
    if (m.body) o.body = m.body;
    var r = await fetch(m.url, o);
    return { text: await r.text() };
  } catch (e) { return { net: true }; }
}

figma.ui.onmessage = async function (m) {
  if (m.type === 'size') return resize(m.h);
  if (m.type === 'ready') return selection();
  if (m.type === 'close') return figma.closePlugin();
  if (!m.id) return;
  var r;
  try { r = m.type === 'context' ? await context() : m.type === 'run' ? await run(m.code) : m.type === 'http' ? await http(m) : {}; }
  catch (e) { r = { ok: false, result: 'Ошибка: ' + String(e && e.message || e), context: '' }; }
  figma.ui.postMessage({ type: 'reply', id: m.id, r: r });
};
