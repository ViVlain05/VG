// VG in Figma — the main thread: reads the selection, runs the AI's code in the open file, keeps the bar in its place.
// Plain ES2017 on purpose: Figma's plugin sandbox is picky about newer syntax.
//
// Normally the user sees none of this window: VG draws ✦ and the bar over Figma itself (app/figma_bar.py) and this plugin only
// reads and draws in the file. The window is for when VG can't (Windows, VG is closed).
//
// Two faces of one window: the bar above Figma's bottom toolbar and, folded, a small ✦ tile beside that toolbar. (Figma lets no
// plugin into the toolbar itself.) Each face remembers where the user dragged it, as an offset in screen pixels from the
// bottom centre of the canvas, so it stays put when the canvas is moved or zoomed and comes back there next time.
var TITLE = 40;
var SIZE = { bar: { w: 600, h: 71 }, min: { w: 70, h: 48 } };
var HOME = { bar: { dx: -300, dy: -76 }, min: { dx: -390, dy: -12 } };       // -76: clear of the toolbar; min: left of it
var st = { min: false, at: {}, pref: {} }, face = 'bar', placed = null;

function spot(f, h) {
  var b = figma.viewport.bounds, z = figma.viewport.zoom, w = SIZE[f].w, o = st.at[f] || HOME[f];
  var W = b.width * z, H = b.height * z, full = h + TITLE;
  var left = Math.max(8, Math.min(W - w - 8, W / 2 + o.dx)), bottom = Math.max(full + 8, Math.min(H - 8, H + o.dy));
  return { x: b.x + left / z, y: b.y + (bottom - full) / z, dx: left - W / 2, dy: bottom - H };
}
// dragged since we last placed it? then this is its place now
function learn() {
  if (!placed) return;
  var p;
  try { p = figma.ui.getPosition().canvasSpace; } catch (e) { return; }
  var b = figma.viewport.bounds, z = figma.viewport.zoom;
  var dx = (p.x - b.x - b.width / 2) * z, dy = (p.y - b.y - b.height) * z + SIZE[face].h + TITLE;
  if (Math.abs(dx - placed.dx) > 3 || Math.abs(dy - placed.dy) > 3) { st.at[face] = { dx: Math.round(dx), dy: Math.round(dy) }; save(); }
}
function put(f, h) {
  face = f; SIZE[f].h = h;
  placed = spot(f, h);
  figma.ui.resize(SIZE[f].w, h);
  figma.ui.reposition(placed.x, placed.y);
}
function room() { return Math.round(figma.viewport.bounds.height * figma.viewport.zoom) - TITLE - 90; }       // how tall the bar may get
function resize(h) {                          // grows upwards: the bottom edge stays where it is
  h = Math.max(60, Math.min(Math.max(580, room()), Math.round(h)));
  if (face !== 'bar' || h === SIZE.bar.h) return;
  learn(); put('bar', h);
}
function fold(on, quiet) {
  if (!quiet) learn();
  st.min = on; save();
  put(on ? 'min' : 'bar', on ? 48 : SIZE.bar.h);
}
function save() { figma.clientStorage.setAsync('vg', st).catch(function () {}); }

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
async function shot(n, max) {
  max = max || 1400;
  if (!n || typeof n.exportAsync !== 'function' || !n.width) return null;
  var side = Math.max(n.width, n.height);
  var o = { format: 'PNG' };
  if (side > max) o.constraint = { type: n.width >= n.height ? 'WIDTH' : 'HEIGHT', value: max };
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
  var pics = [];                                // photos picked on the canvas: «сделай как вот эти»
  for (var i = 0; i < sel.length && i < 6; i++) { var b = await shot(sel[i], sel.length > 1 ? 1000 : 1400); if (b) pics.push({ id: sel[i].id, name: sel[i].name, b64: b }); }
  if (sel.length > 6) t += '\nКартинками приложены только первые 6 из выделенного.';
  return { context: t, images: pics };
}
function selection() {
  var s = figma.currentPage.selection;
  figma.ui.postMessage({ type: 'sel', n: s.length, name: s.length ? String(s[0].name).slice(0, 40) : '' });
}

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
// the person's files by number (figma_files.HOW): VG sends the ones the code names
function given(data) {
  function one(n) { var f = (data || {})[n]; if (!f) throw new Error('файла ' + n + ' нет среди приложенных или он другого вида'); if (f.err) throw new Error('файл ' + n + ': ' + f.err); return f; }
  function bytes(n) { var f = one(n); if (!f.b64) throw new Error('файл ' + n + ' — не картинка и не видео'); return figma.base64Decode(f.b64); }
  return {
    img: async function (n) { return { hash: figma.createImage(bytes(n)).hash, width: one(n).w, height: one(n).h }; },
    video: async function (n) { return { hash: (await figma.createVideoAsync(bytes(n))).hash, width: one(n).w, height: one(n).h }; },
    text: async function (n) { return one(n).text; }
  };
}
async function run(code, data) {
  var logs = [], node = null;
  function log() { logs.push(Array.prototype.map.call(arguments, text).join(' ')); }
  function show(n) { node = n; }
  if (/figma\s*\.\s*(closePlugin|showUI|ui)\b|\bfetch\s*\(/.test(code)) return { ok: false, result: 'Ошибка: closePlugin, showUI, ui и fetch здесь нельзя' };
  if (figma.commitUndo) figma.commitUndo();             // so that ⌘Z takes back exactly this step
  var ok = true, res, mine = given(data);
  try {
    var fn = (0, eval)('(async function (figma, log, show, img, video, text) {\n' + code + '\n})');
    res = 'OK: ' + text(await fn(figma, log, show, mine.img, mine.video, mine.text));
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

async function message(m) {
  if (m.type === 'window') { if (m.on) figma.ui.show(); else figma.ui.hide(); return; }
  if (m.type === 'quit') return figma.closePlugin();
  if (m.type === 'size') return resize(m.h);
  if (m.type === 'fold') return fold(m.on, m.quiet);
  if (m.type === 'pref') { st.pref = m.pref || {}; return save(); }
  if (m.type === 'ready') { figma.ui.postMessage({ type: 'init', min: st.min, pref: st.pref }); figma.ui.postMessage({ type: 'room', h: room() }); return selection(); }
  if (!m.id) return;
  var r;
  try { r = m.type === 'context' ? await context() : m.type === 'run' ? await run(m.code, m.data) : m.type === 'http' ? await http(m) : {}; }
  catch (e) { r = { ok: false, result: 'Ошибка: ' + String(e && e.message || e), context: '' }; }
  figma.ui.postMessage({ type: 'reply', id: m.id, r: r });
}

(async function () {
  try { var old = await figma.clientStorage.getAsync('vg'); if (old) st = { min: !!old.min, at: old.at || {}, pref: old.pref || {} }; } catch (e) { /* first run */ }
  if (figma.command === 'open') st.min = false;         // the VG button in the right panel: asked for the bar itself
  face = st.min ? 'min' : 'bar';
  placed = spot(face, SIZE[face].h);
  figma.showUI(__html__, { width: SIZE[face].w, height: SIZE[face].h, title: 'VG', themeColors: true, visible: false, position: { x: placed.x, y: placed.y } });
  figma.ui.onmessage = message;
  figma.on('selectionchange', selection);
  figma.on('currentpagechange', selection);
  try { figma.root.setRelaunchData({ open: 'Спросить ИИ в этом файле' }); } catch (e) { /* view-only file */ }
})();
