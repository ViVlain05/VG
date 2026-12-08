/* VG intro (Dima, 2026-12-06) — his Pinterest reference #333759022407379112 rebuilt 1:1 for VG, at his request: black,
   blue/violet light from below, a grotesque (Onest) with an italic serif (Noto Serif Display), words that change, a
   fly-through pentagon, the VG logo drawn by two pens, a typed prompt, a grid of results, a giant word, letters that
   fly together among real 3D objects (our own little WebGL ray-marcher, G3), the logo again with the «VG» wordmark.
   Russian copy; the reference's falling-cards bar and its «Download now» are cut.
   Every frame is a pure function of time t, so it can be seeked: /static/intro_sheet.html?a=0&b=8&n=24 is a contact
   sheet, ?play=1 plays it with sound. Sound: the reference track with that bar cut (static/intro.m4a, or SUP/intro.m4a
   if this machine has its own; /api/setup/intro-audio), else our WebAudio synth on the same clock.
   Fonts: static/fonts (OFL). Used by setup.js on the first run; click or Esc skips. */
(() => {
"use strict";
const BEAT = 0.577, DROP = 8.48, MASTER = 0.25;    // ~104 BPM like the reference; the groove starts with the mark
const CUT = DROP + 17 * BEAT, SHIFT = 4 * BEAT;     // 18.29: the reference's cards bar (4 beats) is cut here
const DUR = 25.6;
const TW = (t) => CUT + (t - 19.8) * .4, TL = (t) => CUT + .04 + (t - 20.05) * .75;   // the wall's objects / letters, entering on the cut
const W0 = 1280, H0 = 800;                           // stage units; scaled to the window, light layers stay full-bleed

const EZ = {
  l: (t) => t, s: (t) => -(Math.cos(Math.PI * t) - 1) / 2,
  i2: (t) => t * t, i3: (t) => t * t * t, o2: (t) => 1 - (1 - t) ** 2, o3: (t) => 1 - (1 - t) ** 3,
  o4: (t) => 1 - (1 - t) ** 4, o5: (t) => 1 - (1 - t) ** 5,
  io2: (t) => t < .5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2, io3: (t) => t < .5 ? 4 * t ** 3 : 1 - (-2 * t + 2) ** 3 / 2,
  io4: (t) => t < .5 ? 8 * t ** 4 : 1 - (-2 * t + 2) ** 4 / 2,
  bk: (t) => 1 + 2.4 * (t - 1) ** 3 + 1.4 * (t - 1) ** 2,          // small overshoot, settles
  sp: (t) => 1 - Math.exp(-7 * t) * Math.cos(11 * t),               // spring
};
const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
const ramp = (cols, v) => {
  const i = Math.max(0, Math.min(cols.length - 1, v)), k = Math.min(cols.length - 2, Math.floor(i)), p = i - k;
  if (cols.length === 1) return cols[0];
  const A = hex(cols[k]), B = hex(cols[k + 1]);
  return `rgb(${A.map((a, j) => Math.round(a + (B[j] - a) * p)).join(",")})`;
};

const SI = "stroke='currentColor' stroke-width='1.7' fill='none' stroke-linecap='round' stroke-linejoin='round'";
const ICON = {
  img: `<svg viewBox='0 0 24 24' ${SI}><rect x='3.5' y='4.5' width='17' height='15' rx='3'/><circle cx='9' cy='10' r='1.6'/><path d='M4 17l4.5-4.5 3.5 3.5 2.5-2.5L20 19'/></svg>`,
  ai: `<svg viewBox='0 0 24 24' ${SI}><path d='M10 4.5c.6 3.6 2 5 5.5 5.5-3.5.6-4.9 2-5.5 5.5-.6-3.5-2-4.9-5.5-5.5 3.5-.5 4.9-1.9 5.5-5.5z'/><path d='M17.5 14c.3 1.7.9 2.3 2.5 2.5-1.6.3-2.2.9-2.5 2.5-.3-1.6-.9-2.2-2.5-2.5 1.6-.2 2.2-.8 2.5-2.5z'/></svg>`,
  play: `<svg viewBox='0 0 24 24' ${SI}><rect x='3.5' y='5' width='17' height='14' rx='3'/><path d='M10.5 9.3v5.4l4.4-2.7z'/></svg>`,
  mic: `<svg viewBox='0 0 24 24' fill='currentColor'><rect x='8.6' y='2.8' width='6.8' height='11.6' rx='3.4'/><path d='M5.6 11.2a6.4 6.4 0 0 0 12.8 0' fill='none' stroke='currentColor' stroke-width='2' stroke-linecap='round'/><path d='M12 17.6v3.4M8.8 21h6.4' stroke='currentColor' stroke-width='2' stroke-linecap='round'/></svg>`,
};

const PT = (cx, cy, r, a) => [cx + r * Math.cos(a * Math.PI / 180), cy + r * Math.sin(a * Math.PI / 180)];
const F2 = (q) => q.map((v) => v.toFixed(2)).join(" ");

/* the VG logo (Dima's, static/vg-logo.svg): two interlaced rings at ±45° in a ±100 frame. It draws like the reference's
   logo: from the left point where the rings merge two pens run round them in mirror — the ring that is on top at a
   crossing always gets there first, so nothing shows early; masks reveal the exact traced outline along centre lines */
const MK = { a: 118.5, b: 43.4, t: 21.4, w: 32, c: "0 .3" };   // the rings' centre-line ellipse (fit to the outline), stroke, reveal width
const RING = (() => {                                     // one ring's centre line in its own frame, from the merge point towards its tip
  const X = Math.SQRT2 / Math.hypot(1 / MK.a, 1 / MK.b), th = Math.atan2(X / Math.SQRT2 / MK.b, -X / Math.SQRT2 / MK.a);
  const p = (k) => F2([MK.a * Math.cos(th + k * 2.0944), MK.b * Math.sin(th + k * 2.0944)]);
  return `M${p(0)} A${MK.a} ${MK.b} 0 0 1 ${p(1)} A${MK.a} ${MK.b} 0 0 1 ${p(2)} A${MK.a} ${MK.b} 0 0 1 ${p(3)}`;
})();
const RINGS = [`translate(${MK.c}) rotate(45)`, `translate(${MK.c}) scale(1 -1) rotate(45)`];
let LOGO = null;                                          // the traced outline (path d), loaded once
async function loadLogo() {
  if (LOGO !== null) return;
  try { const r = await fetch("/static/vg-logo.svg"), m = r.ok && (await r.text()).match(/\sd="([^"]+)"/); LOGO = m ? m[1] : ""; }
  catch (e) { LOGO = ""; }
}
const logoArt = () => LOGO ? `<path fill-rule="evenodd" d="${LOGO}"/>`   // fallback: plain rings
  : `<g fill="none" stroke="currentColor" stroke-width="${MK.t}">${RINGS.map((t) => `<ellipse rx="${MK.a}" ry="${MK.b}" transform="${t}"/>`).join("")}</g>`;
const markSVG = (id) => `<svg class="vi-msvg" viewBox="-100 -100 200 200" width="200" height="200"><defs>
  <mask id="vi-mk${id}" maskUnits="userSpaceOnUse" x="-112" y="-112" width="224" height="224">${RINGS.map((t) => `<path class="m-r" d="${RING}"
    transform="${t}" pathLength="1" stroke="#fff" stroke-width="${MK.w}" fill="none" stroke-linecap="round" stroke-dasharray="1.02 1.02" stroke-dashoffset="1.02"/>`).join("")}
  <rect class="m-f" x="-112" y="-112" width="224" height="224" fill="#fff" opacity="0"/></mask></defs><g mask="url(#vi-mk${id})">${logoArt()}</g></svg>`;
const markStatic = (c) => `<svg viewBox="-100 -100 200 200" width="100%" style="fill:${c};color:${c}">${logoArt()}</svg>`;

const CSS = `
@font-face{font-family:"VG Onest";src:url(/static/fonts/onest.woff2) format("woff2");font-weight:100 900;font-display:block}
@font-face{font-family:"VG Serif";src:url(/static/fonts/serif-it.woff2) format("woff2");font-style:italic;font-weight:300 600;font-display:block}
.vi{position:absolute;inset:0;overflow:hidden;background:#000;-webkit-user-select:none;user-select:none;cursor:default}
.vi *{box-sizing:border-box}
.vi-full{position:absolute;inset:0;pointer-events:none}
.vi-stage{position:absolute;left:50%;top:50%;width:${W0}px;height:${H0}px;margin:${-H0 / 2}px 0 0 ${-W0 / 2}px;transform:scale(var(--k,1))}
.vi-cam,.vi-flt{position:absolute;inset:0;transform-origin:50% 50%}
.vi-a{position:absolute;left:50%;top:50%}
.vi-g{font-family:"VG Onest",-apple-system,system-ui,sans-serif;font-weight:500;letter-spacing:-.025em}
.vi-s{font-family:"VG Serif",ui-serif,Georgia,serif;font-style:italic;font-weight:400;letter-spacing:-.005em}
.vi-line{display:flex;align-items:baseline;white-space:nowrap;line-height:1.2;color:#f2f3f7}
.vi-line>span{display:block;flex:none;min-width:0}
.vi-rel{position:relative;isolation:isolate}
.vi-sel{position:absolute;left:-.1em;right:-.12em;top:.16em;bottom:.02em;background:#2157ff;z-index:-1;transform-origin:100% 50%}
.vi-md,.vi-dot{position:absolute;left:50%;top:50%;display:block;background:currentColor}
.vi-bg{background:#000}
.vi-tun{background:linear-gradient(180deg,#8ea4ff 0%,#7fdcff 44%,#6283ff 76%,#3c4fe2 100%)}
.vi-tun2{background:radial-gradient(ellipse 85% 75% at 50% 42%,#221d48 0%,#4a41c6 55%,#8395ff 100%)}
.vi-lens{background:radial-gradient(ellipse 70% 46% at 50% 0%,rgba(0,0,0,.78),rgba(0,0,0,0) 100%),radial-gradient(ellipse 66% 60% at 50% 58%,#b4b5c0 0%,#9c9da9 30%,#666774 58%,#1b1b23 86%,#0a0a0f 100%)}
.vi-lens::after{content:"";position:absolute;inset:0;background:radial-gradient(circle at 97% 104%,rgba(48,92,255,.95),rgba(48,92,255,0) 36%),radial-gradient(circle at 3% 104%,rgba(225,225,255,.5),rgba(0,0,0,0) 30%)}
.vi-lens2{background:radial-gradient(ellipse 52% 40% at 50% 60%,rgba(236,236,244,.32),rgba(236,236,244,0) 72%)}
.vi-dim{background:radial-gradient(ellipse 80% 70% at 50% 30%,#000 0%,rgba(0,0,0,.6) 60%,rgba(0,0,0,.15) 100%)}
.vi-glow i{position:absolute;border-radius:50%;display:block}
.vi-glow .g1{left:-20%;bottom:-48%;width:80%;height:84%;background:radial-gradient(closest-side,rgba(242,240,255,.95),rgba(182,174,255,.62) 46%,rgba(120,110,255,0));filter:blur(26px)}
.vi-glow .g2{right:-24%;bottom:-52%;width:88%;height:88%;background:radial-gradient(closest-side,rgba(58,96,255,1),rgba(40,72,255,.62) 50%,rgba(40,72,255,0));filter:blur(24px)}
.vi-glow .g0{left:3%;right:3%;top:-34%;bottom:15%;background:radial-gradient(closest-side,#000 68%,rgba(0,0,0,.86) 83%,rgba(0,0,0,0));filter:blur(16px)}
.vi-sq{overflow:visible}
.vi-mark{width:200px;height:200px}
.vi-msvg{position:absolute;left:0;top:0;overflow:visible;fill:#fff;color:#fff}
.vi-wm{color:#fff}
.vi-cardw{width:430px;height:150px;border-radius:18px;background:#fff;border:1.5px solid #dfe4ef;box-shadow:0 22px 60px rgba(30,50,120,.10)}
.vi-cmark{position:absolute;right:22px;top:20px;width:48px;line-height:0}
.vi-ctext{position:absolute;left:28px;bottom:24px;font-size:46px;color:#3f6fea;display:flex;align-items:center;line-height:1}
.vi-caret{display:block;width:3px;height:44px;background:#3f6fea;margin-left:3px;border-radius:2px}
.vi-board{width:0;height:0;perspective:900px}
.vi-board>*{position:absolute;left:0;top:0}
.vi-grid line,.vi-grid path{stroke:rgba(255,255,255,.2);stroke-width:1.4;fill:none}
.vi-grid .d{stroke:rgba(255,255,255,.3);stroke-dasharray:2 7}
.vi-grid circle{fill:rgba(255,255,255,.7)}
.vi-ic{width:34px;height:34px;color:#4a6cff;line-height:0}
.vi-ic.w{color:rgba(255,255,255,.85);width:24px;height:24px}
.vi-ic svg{width:100%;height:100%}
.vi-mini{width:44px;line-height:0}
.vi-tile{border-radius:8px;box-shadow:0 14px 34px rgba(0,0,0,.45),inset 0 0 0 1px rgba(255,255,255,.08)}
.vi-t1{background:radial-gradient(circle at 54% 30%,#ffe3f1 0 6%,#ff9ed2 11%,rgba(255,158,210,0) 22%),radial-gradient(ellipse 62% 46% at 50% 86%,#ff58c4 0%,#b73cff 46%,rgba(183,60,255,0) 76%),radial-gradient(circle at 18% 18%,#86d4ff,rgba(134,212,255,0) 46%),linear-gradient(160deg,#9483ff,#2b2f9e)}
.vi-t2{background:radial-gradient(circle at 70% 26%,#f6ffd6 0 5%,rgba(246,255,214,0) 20%),radial-gradient(ellipse 70% 55% at 30% 80%,#3fa45a,rgba(63,164,90,0) 70%),linear-gradient(135deg,#dcff7e,#7cd860 50%,#1d6b4a)}
.vi-t3{background:radial-gradient(ellipse 26% 42% at 46% 78%,#2a1a2c 0 60%,rgba(42,26,44,0) 62%),radial-gradient(circle at 46% 38%,#3a2430 0 9%,rgba(58,36,48,0) 11%),radial-gradient(ellipse 90% 40% at 70% 60%,rgba(255,240,180,.7),rgba(255,240,180,0) 60%),linear-gradient(180deg,#5c9cff 0%,#ffc27a 52%,#ff6a3c 100%)}
.vi-t4{background:radial-gradient(ellipse 40% 30% at 35% 60%,#f6d6c4 0 50%,rgba(246,214,196,0) 52%),radial-gradient(ellipse 34% 26% at 70% 44%,#f2cdb8 0 50%,rgba(242,205,184,0) 52%),linear-gradient(120deg,#c9d6ff,#eef1ff 50%,#9fb3ff)}
.vi-t5{background:radial-gradient(circle at 36% 34%,#fff 0 3%,#bfaeff 9%,#6b4bff 36%,#1b1166 72%),#0b0830}
.vi-t6{background:linear-gradient(180deg,#0b1d4a,#1e64ff 58%,#86e4ff)}
.vi-o3,.vi-o3b{line-height:0}.vi-o3b{position:relative}
.vi-num{font-family:"VG Serif",Georgia,serif;font-style:italic;color:#5b7dff;font-size:42px;width:240px;text-align:right;line-height:1}
.vi-tag{width:30px;height:30px;color:#c6ff3a;line-height:0;filter:drop-shadow(0 0 6px rgba(198,255,58,.35))}
.vi-tag svg{width:100%;height:100%}
.vi-big{overflow:visible}
.vi-vline{width:2.5px;background:#4a6cff;transform-origin:50% 0}
.vi-o>b{display:block;position:relative}
.vi-ghost{position:absolute;left:0;top:0;pointer-events:none}
.vi-skip{position:absolute;right:20px;bottom:18px;z-index:9;font:500 12px "VG Onest",system-ui;letter-spacing:.01em;color:rgba(255,255,255,.6);
  background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.14);padding:7px 13px;border-radius:999px;cursor:pointer;opacity:0;
  transition:opacity .8s ease,color .3s ease,background .3s ease,border-color .3s ease;-webkit-backdrop-filter:blur(10px);backdrop-filter:blur(10px)}
.vi-skip.on{opacity:1}.vi-skip:hover{color:#fff}
.vi.light .vi-skip{color:rgba(20,24,40,.55);background:rgba(20,30,80,.05);border-color:rgba(20,30,80,.12)}
`;

function css() {
  if (document.getElementById("vi-css")) return;
  const s = document.createElement("style"); s.id = "vi-css"; s.textContent = CSS; document.head.appendChild(s);
}
function mk(parent, tag, cls, html) {
  const e = document.createElement(tag || "div");
  if (cls) e.setAttribute("class", cls);
  if (html != null) e.innerHTML = html;
  parent.appendChild(e);
  return e;
}
function frag(parent, html) {          // parse one element (an <svg>) and append it as is
  const t = document.createElement("div"); t.innerHTML = html.trim();
  const e = t.firstElementChild; parent.appendChild(e); return e;
}

/* ---------- a tiny seekable timeline: value(t) for every (element, property) ---------- */
const TK = ["x", "y", "s", "sx", "sy", "r", "rx", "ry", "sk"];
const DEF = { x: 0, y: 0, s: 1, sx: 1, sy: 1, r: 0, rx: 0, ry: 0, sk: 0, o: 1, b: 0 };
const FX = {
  w: (e, v) => { e.style.width = v.toFixed(2) + "px"; },
  h: (e, v) => { e.style.height = v.toFixed(2) + "px"; },
  ml: (e, v) => { e.style.marginLeft = v.toFixed(2) + "px"; },
  rad: (e, v) => { e.style.borderRadius = v.toFixed(2) + "px"; },
  col: (e, v) => { e.style.color = ramp(e._pal, v); },
  bgw: (e, v) => { e.style.background = ramp(["#000000", "#f6f7fa"], v); },
  ax: (e, v) => { e._o3.rot[0] = v; }, ay: (e, v) => { e._o3.rot[1] = v; }, az: (e, v) => { e._o3.rot[2] = v; },   // a 3D object's turn
};
function Engine() {
  const items = [], map = new Map(), each = [], post = [];
  const reg = (el, init = {}, opt = {}) => {
    const it = { el, init, tr: {}, c: opt.c !== false, tf: opt.tf !== false, fx: opt.fx || {}, last: {} };
    items.push(it); map.set(el, it); return el;
  };
  const A = (el, t0, d, props, ez = "o3") => {
    const it = map.get(el) || map.get(reg(el));
    for (const k in props) {
      const v = props[k];
      (it.tr[k] = it.tr[k] || []).push(Array.isArray(v) ? { t0, d, v0: v[0], v1: v[1], ez } : { t0, d, v0: undefined, v1: v, ez });
    }
  };
  const fin = () => {
    for (const it of items) {
      for (const k in it.tr) {
        const a = it.tr[k].sort((p, q) => p.t0 - q.t0);
        let prev = k in it.init ? it.init[k] : (k in DEF ? DEF[k] : (a[0].v0 !== undefined ? a[0].v0 : 0));
        for (const s of a) { if (s.v0 === undefined) s.v0 = prev; prev = s.v1; }
      }
      it.ks = new Set([...Object.keys(it.init), ...Object.keys(it.tr)]);
      it.hasT = it.tf && (it.c || TK.some((k) => it.ks.has(k)));
      it.fxk = [...it.ks].filter((k) => it.fx[k] || FX[k]);
    }
  };
  const val = (it, k, t) => {
    const a = it.tr[k];
    if (!a) return k in it.init ? it.init[k] : (DEF[k] !== undefined ? DEF[k] : 0);
    let s = null;
    for (const x of a) { if (x.t0 <= t) s = x; else break; }
    if (!s) return k in it.init ? it.init[k] : a[0].v0;
    if (s.d <= 0 || t >= s.t0 + s.d) return s.v1;
    return s.v0 + (s.v1 - s.v0) * EZ[s.ez]((t - s.t0) / s.d);
  };
  const render = (t) => {
    for (const f of each) f(t);
    for (const it of items) {
      const e = it.el, st = e.style, L = it.last;
      if (it.ks.has("o")) {
        const o = val(it, "o", t), vis = o > 0.003;
        if (L.vis !== vis) { st.visibility = vis ? "" : "hidden"; L.vis = vis; }
        if (!vis) continue;
        const os = o >= 0.999 ? "" : o.toFixed(3);
        if (L.o !== os) { st.opacity = os; L.o = os; }
      }
      if (it.hasT) {
        const g = (k) => it.ks.has(k) ? val(it, k, t) : DEF[k];
        const s = g("s"), sx = g("sx") * s, sy = g("sy") * s, r = g("r"), rx = g("rx"), ry = g("ry"), sk = g("sk");
        let tf = (it.c ? "translate(-50%,-50%) " : "") + `translate3d(${g("x").toFixed(2)}px,${g("y").toFixed(2)}px,0)`;
        if (rx) tf += ` rotateX(${rx.toFixed(2)}deg)`;
        if (ry) tf += ` rotateY(${ry.toFixed(2)}deg)`;
        if (r) tf += ` rotate(${r.toFixed(2)}deg)`;
        if (sk) tf += ` skewX(${sk.toFixed(2)}deg)`;
        if (Math.abs(sx - 1) > 1e-4 || Math.abs(sy - 1) > 1e-4) tf += ` scale(${sx.toFixed(4)},${sy.toFixed(4)})`;
        if (L.tf !== tf) { st.transform = tf; L.tf = tf; }
      }
      if (it.ks.has("b")) {
        const b = val(it, "b", t), fs = b > 0.05 ? `blur(${b.toFixed(2)}px)` : "none";
        if (L.b !== fs) { st.filter = fs; L.b = fs; }
      }
      for (const k of it.fxk) {
        const v = val(it, k, t);
        if (L["f" + k] !== v) { L["f" + k] = v; (it.fx[k] || FX[k])(e, v, t); }
      }
    }
    for (const f of post) f(t);
  };
  return { reg, A, fin, render, each: (f) => each.push(f), post: (f) => post.push(f), val: (el, k, t) => val(map.get(el), k, t) };
}

/* a row of words that sit on one baseline; spans can change width / gap so the row re-centres itself */
function line(parent, parts, cls = "") {
  const box = mk(parent, "div", "vi-a vi-line " + cls);
  const sp = parts.map(([txt, f, z, w]) => {
    const s = mk(box, "span", f === "s" ? "vi-s" : "vi-g");
    s.textContent = txt; s.style.fontSize = z + "px";
    if (w) s.style.fontWeight = w;
    return s;
  });
  return { box, sp };
}

/* real 3D objects (Dima: 3D, not flat shapes that spin): one hidden WebGL canvas ray-marches each object's distance
   field — sphere, striped sphere, pill, ring, arc, plus — lit like a studio (key from the top left, the scene's blue
   and lilac glow from below, a soft box in the reflections), and copies the picture into the object's own 2D canvas.
   So the timeline keeps placing, scaling and blurring them as DOM elements; only the turn is real 3D. */
const PAL = {
  blue: [[.83, .86, 1], [.2, .27, .94], [.07, .09, .5]],
  plus: [[.65, .73, 1], [.24, .36, 1], [.1, .16, .7]],
  pink: [[1, .48, .84], [1, .18, .63], [.76, .24, 1]],
};
const G3 = (() => {
  const N = 512;
  let gl = null, glc = null, U = {}, ok = null;
  const VS = "attribute vec2 p;varying vec2 v;void main(){v=p*.5+.5;gl_Position=vec4(p,0.,1.);}";
  const FS = `precision highp float;
varying vec2 v;
uniform vec2 uRes; uniform mat3 uRot; uniform int uKind; uniform vec3 uC0, uC1, uC2;
float sdRBox(vec3 p, vec3 b, float r){ vec3 q = abs(p) - b + r; return length(max(q, 0.)) + min(max(q.x, max(q.y, q.z)), 0.) - r; }
float smin(float a, float b, float k){ float h = clamp(.5 + .5 * (b - a) / k, 0., 1.); return mix(b, a, h) - k * h * (1. - h); }
float map(vec3 w){
  vec3 p = w * uRot;
  if (uKind == 1) { p.y -= clamp(p.y, -.58, .58); return length(p) - .34; }
  if (uKind == 2) { vec2 q = vec2(length(p.xy) - .6, p.z); return length(q) - .25; }
  if (uKind == 3) { p.y = -p.y; p.x = abs(p.x); vec2 sc = vec2(.9945, -.1045);
    float k = (sc.y * p.x > sc.x * p.y) ? dot(p.xy, sc) : length(p.xy);
    return sqrt(max(dot(p, p) + .3844 - 1.24 * k, 0.)) - .2; }
  if (uKind == 4) return smin(sdRBox(p, vec3(.88, .3, .3), .15), sdRBox(p, vec3(.3, .88, .3), .15), .05);
  return length(p) - .9;
}
vec3 nrm(vec3 p){ vec2 e = vec2(.0012, -.0012);
  return normalize(e.xyy * map(p + e.xyy) + e.yyx * map(p + e.yyx) + e.yxy * map(p + e.yxy) + e.xxx * map(p + e.xxx)); }
vec3 env(vec3 r){
  vec3 c = mix(vec3(.015, .02, .06), vec3(.05, .06, .14), smoothstep(-1., 1., r.y));
  c += vec3(1., 1., 1.05) * 1.5 * smoothstep(.5, .92, dot(r, normalize(vec3(-.5, .7, .5))));
  c += vec3(.25, .42, 1.) * 1.1 * smoothstep(.1, .9, dot(r, normalize(vec3(.6, -.7, .3))));
  c += vec3(.85, .8, 1.) * .55 * smoothstep(.2, .9, dot(r, normalize(vec3(-.7, -.6, .3))));
  return c;
}
void main(){
  vec2 uv = v * 2. - 1.;
  vec3 ro = vec3(0., 0., 4.), rd = normalize(vec3(uv * 1.12, -4.));
  float b = dot(ro, rd), h = b * b - (dot(ro, ro) - 1.69);
  if (h < 0.) { gl_FragColor = vec4(0.); return; }
  h = sqrt(h);
  float t = -b - h, t1 = -b + h, dm = 1e9, tm = t; bool hit = false;
  for (int i = 0; i < 110; i++) {
    float d = map(ro + rd * t);
    if (d < dm) { dm = d; tm = t; }
    if (d < .0004) { hit = true; break; }
    t += d * .9;
    if (t > t1) break;
  }
  float cov = hit ? 1. : clamp(1. - dm * uRes.y / 2.24, 0., 1.);
  if (cov <= 0.) { gl_FragColor = vec4(0.); return; }
  vec3 p = ro + rd * tm, n = nrm(p), vv = -rd, lp = p * uRot, ln = n * uRot;
  vec3 alb = mix(uC2, uC1, smoothstep(-1., .5, ln.y));
  if (uKind == 3) alb = mix(uC0, uC2, smoothstep(-.7, .7, lp.x)) * mix(.8, 1., smoothstep(-1., .6, ln.y));
  if (uKind == 5) alb = mix(alb, uC0, (1. - smoothstep(.05, .12, abs(fract((lp.x + lp.y) * 3.4) - .5))) * .75);
  vec3 L1 = normalize(vec3(-.5, .75, .55)), L2 = normalize(vec3(.65, -.65, .35)), L3 = normalize(vec3(-.7, -.55, .35));
  vec3 col = alb * (.14 + 1.05 * max(dot(n, L1), 0.) + vec3(.3, .45, 1.) * .9 * max(dot(n, L2), 0.) + vec3(.8, .75, 1.) * .4 * max(dot(n, L3), 0.));
  float fr = pow(1. - max(dot(n, vv), 0.), 4.);
  col += env(reflect(rd, n)) * (.07 + .75 * fr);
  col += pow(max(dot(n, normalize(L1 + vv)), 0.), 80.) * .95;
  col = col / (1. + .16 * col);
  gl_FragColor = vec4(col * cov, cov);
}`;
  const init = () => {
    if (ok !== null) return ok;
    try {
      glc = document.createElement("canvas"); glc.width = glc.height = N;
      gl = glc.getContext("webgl", { premultipliedAlpha: true, preserveDrawingBuffer: true, antialias: false, alpha: true });
      if (!gl) return (ok = false);
      const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
        if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s)); return s; };
      const pr = gl.createProgram(); gl.attachShader(pr, sh(gl.VERTEX_SHADER, VS)); gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, FS));
      gl.linkProgram(pr); if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(pr));
      gl.useProgram(pr);
      gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
      const a = gl.getAttribLocation(pr, "p"); gl.enableVertexAttribArray(a); gl.vertexAttribPointer(a, 2, gl.FLOAT, false, 0, 0);
      ["uRes", "uRot", "uKind", "uC0", "uC1", "uC2"].forEach((k) => { U[k] = gl.getUniformLocation(pr, k); });
      ok = true;
    } catch (e) { console.warn("[intro] 3D off:", e.message); ok = false; }
    return ok;
  };
  const rotM = (ax, ay, az) => {                         // R = Rz·Ry·Rx (degrees), column-major
    const r = Math.PI / 180, ca = Math.cos(ax * r), sa = Math.sin(ax * r), cb = Math.cos(ay * r), sb = Math.sin(ay * r),
      cc = Math.cos(az * r), sc = Math.sin(az * r);
    return new Float32Array([cc * cb, sc * cb, -sb, cc * sb * sa - sc * ca, sc * sb * sa + cc * ca, cb * sa, cc * sb * ca + sc * sa, sc * sb * ca - cc * sa, cb * ca]);
  };
  const KIND = { sph: 0, pill: 1, ring: 2, arc: 3, plus: 4, sphs: 5 };
  const make = (kind, css, pal) => {
    const c = document.createElement("canvas"), n = Math.min(N, Math.round(css * 2.6)), ctx = c.getContext("2d");
    c.width = c.height = n; c.style.cssText = `width:${css}px;height:${css}px;display:block`;
    const o = { el: c, rot: [0, 0, 0], last: "", draw() {
      const key = o.rot.map((x) => x.toFixed(2)).join(); if (key === o.last) return; o.last = key;
      ctx.clearRect(0, 0, n, n);
      if (!init()) {                                         // no WebGL: a plain shaded disc
        const g = ctx.createRadialGradient(n * .38, n * .32, 0, n / 2, n / 2, n * .45), q = (v) => `rgb(${v.map((x) => Math.round(x * 255))})`;
        g.addColorStop(0, q(pal[0])); g.addColorStop(.5, q(pal[1])); g.addColorStop(1, q(pal[2]));
        ctx.fillStyle = g; ctx.beginPath(); ctx.arc(n / 2, n / 2, n * .4, 0, 7); ctx.fill(); return;
      }
      gl.viewport(0, 0, n, n); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
      gl.uniform2f(U.uRes, n, n); gl.uniformMatrix3fv(U.uRot, false, rotM(o.rot[0], o.rot[1], o.rot[2])); gl.uniform1i(U.uKind, KIND[kind]);
      gl.uniform3fv(U.uC0, pal[0]); gl.uniform3fv(U.uC1, pal[1]); gl.uniform3fv(U.uC2, pal[2]);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      ctx.drawImage(glc, 0, N - n, n, n, 0, 0, n, n);
    } };
    c._o3 = o;
    return o;
  };
  return { make };
})();

let UID = 0;
async function mount(host, opt = {}) {
  css();
  await loadLogo();
  const uid = ++UID;
  const E = Engine(), R = E.reg, A = E.A;
  const root = mk(host, "div", "vi");
  const bg = mk(root, "div", "vi-full vi-bg");
  const tun = mk(root, "div", "vi-full vi-tun"), tun2 = mk(root, "div", "vi-full vi-tun2");
  const lens = mk(root, "div", "vi-full vi-lens"), lens2 = mk(root, "div", "vi-full vi-lens2"), dim = mk(root, "div", "vi-full vi-dim");
  const glow = mk(root, "div", "vi-full vi-glow", "<i class='g1'></i><i class='g2'></i><i class='g0'></i>");
  const stage = mk(root, "div", "vi-stage");
  const cam = mk(stage, "div", "vi-cam");
  const flt = mk(cam, "div", "vi-flt");
  const fit = () => { const k = Math.min(root.clientWidth / W0, root.clientHeight / H0) || 1; stage.style.setProperty("--k", k.toFixed(4)); };
  fit();
  const ro = window.ResizeObserver ? new ResizeObserver(fit) : null;
  if (ro) ro.observe(root);

  /* ===== build every scene first (so fonts can be measured), then write the timeline ===== */
  // S1 · «Новая • эра»
  const l1 = line(flt, [["Новая", "g", 68], ["эра", "s", 84]]);
  const [a1, a2] = l1.sp; a2.classList.add("vi-rel");
  const sel = mk(a2, "i", "vi-sel"), md = mk(l1.box, "i", "vi-md");
  // S2 · «Но рамки остались.»
  const l2 = line(flt, [["рамки", "s", 88], ["остались.", "g", 72, 600]]);
  l2.sp[0].innerHTML = `<span class="vi-g" style="font-style:normal;font-size:72px;margin-right:.3em">Но</span>рамки`;
  // S3 · the glowing pentagon we fly through
  // a soft, thick, round-cornered band of light (Dima: no sharp outline — like the reference, heavily blurred)
  const PV = [0, 1, 2, 3, 4].map((k) => PT(0, 18, 172, -90 + k * 72)), RC = 58;
  const PG = PV.map((p, k) => {
    const a = PV[(k + 4) % 5], b = PV[(k + 1) % 5], u = (q) => { const l = Math.hypot(q[0] - p[0], q[1] - p[1]); return [p[0] + (q[0] - p[0]) * RC / l, p[1] + (q[1] - p[1]) * RC / l]; };
    return `${k ? "L" : "M"}${F2(u(a))} Q${F2(p)} ${F2(u(b))}`;
  }).join(" ") + "Z";
  const sqSVG = (id) => `<svg class="vi-a vi-sq" width="520" height="520" viewBox="-260 -260 520 520">
    <defs><filter id="vi-b30-${id}" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="30"/></filter>
    <filter id="vi-b12-${id}" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="13"/></filter>
    <filter id="vi-b5-${id}" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="6"/></filter></defs>
    <g fill="none" stroke-linejoin="round"><path d="${PG}" stroke="#3558ff" stroke-width="78" opacity=".75" filter="url(#vi-b30-${id})"/>
    <path d="${PG}" stroke="#6aa6ff" stroke-width="40" opacity=".9" filter="url(#vi-b12-${id})"/>
    <path d="${PG}" stroke="#bfe0ff" stroke-width="16" opacity=".9" filter="url(#vi-b5-${id})"/></g></svg>`;
  const sq1 = frag(flt, sqSVG(uid + "a")), sq2 = frag(flt, sqSVG(uid + "b"));
  // S4 · «Поэтому мы их убрали.» big on the light, then small; words leave one by one
  const l4 = line(flt, [["Поэтому", "g", 96], ["мы", "g", 96], ["их", "g", 96], ["убрали.", "g", 96]]);
  l4.box.style.color = "#1c2352";
  const l5 = line(flt, [["Поэтому", "g", 46], ["мы", "g", 46], ["их", "g", 46], ["убрали", "s", 55], [".", "s", 55]]);
  // S5 · the period leaves as a dot, the mark draws from it
  const dot5 = mk(flt, "i", "vi-dot");
  let MID = 0;
  const mkMark = () => { const m = mk(flt, "div", "vi-a vi-mark", markSVG(uid + "-" + (++MID)));
    return { m, rv: [...m.querySelectorAll(".m-r")], fl: m.querySelector(".m-f") }; };
  const M1 = mkMark();
  // S6 · prompt card
  const card = mk(flt, "div", "vi-a vi-cardw", `<div class="vi-cmark">${markStatic("#3f6fea")}</div>
    <div class="vi-ctext vi-g"><span class="vi-ct"></span><i class="vi-caret"></i></div>`);
  const ct = card.querySelector(".vi-ct"), caret = card.querySelector(".vi-caret");
  // S7 · grid of results
  const board = mk(flt, "div", "vi-a vi-board");
  const GX = [-980, -560, -330, 190, 520, 880, 1250], GY = [-700, -330, -120, 130, 330, 640, 900];
  const grid = frag(board, `<svg class="vi-grid" width="3200" height="2400" viewBox="-1600 -1200 3200 2400">
    ${GX.map((x, i) => `<line class="${i % 3 === 1 ? "d" : ""}" x1="${x}" y1="-1200" x2="${x}" y2="1200"/>`).join("")}
    ${GY.map((y, i) => `<line class="${i % 3 === 2 ? "d" : ""}" x1="-1600" y1="${y}" x2="1600" y2="${y}"/>`).join("")}
    <path class="d" d="M190 -120 A250 250 0 0 1 440 130"/><path class="d" d="M880 330 A310 310 0 0 0 570 640"/>
    ${[[-560, -120], [190, 130], [520, 330], [880, 640], [-330, 330], [190, -330]].map(([x, y]) => `<circle cx="${x}" cy="${y}" r="2.4"/>`).join("")}
  </svg>`);
  const bw1 = mk(board, "div", "vi-g"), bw2 = mk(board, "div", "vi-g");
  bw1.textContent = "Создавай"; bw2.textContent = "Монтируй";
  [bw1, bw2].forEach((e) => { e.style.cssText = "font-size:76px;color:#f2f3f7;white-space:nowrap;line-height:1"; });
  const bm1 = mk(board, "div", "vi-mini", markStatic("#ffffff")), bm2 = mk(board, "div", "vi-mini", markStatic("#ffffff"));
  const bi1 = mk(board, "div", "vi-ic", ICON.img), bi2 = mk(board, "div", "vi-ic w", ICON.ai), bi3 = mk(board, "div", "vi-ic w", ICON.play);
  const tile = (cls, w, h) => { const e = mk(board, "div", "vi-tile " + cls); e.style.width = w + "px"; e.style.height = h + "px"; return e; };
  const T1 = tile("vi-t1", 176, 150), T2 = tile("vi-t2", 168, 146), T3 = tile("vi-t3", 280, 214), T4 = tile("vi-t4", 270, 170);
  const num = mk(board, "div", "vi-num"), tag = mk(board, "div", "vi-tag", ICON.mic);
  const O3 = [];                                          // every 3D object, redrawn after each frame while it is on screen
  const obj3 = (parent, kind, css, pal, cls = "vi-o3") => { const o = G3.make(kind, css, pal), e = mk(parent, "div", cls);
    e.appendChild(o.el); e._o3 = o; o.box = e; O3.push(o); return e; };
  const P1 = obj3(board, "plus", 112, PAL.plus), P2 = obj3(board, "plus", 90, PAL.plus), RG = obj3(board, "ring", 96, PAL.blue);
  // S8 · giant «Быстро» (SVG text: displacement + horizontal motion blur), then «Быстро и удобно»
  const big = frag(flt, `<svg class="vi-a vi-big" width="${W0}" height="${H0}" viewBox="${-W0 / 2} ${-H0 / 2} ${W0} ${H0}">
    <defs><filter id="vi-dsp-${uid}" x="-6%" y="-40%" width="112%" height="180%" color-interpolation-filters="sRGB">
      <feTurbulence type="fractalNoise" baseFrequency="0.006 0.045" numOctaves="2" seed="7" result="n"/>
      <feDisplacementMap in="SourceGraphic" in2="n" scale="30" xChannelSelector="R" yChannelSelector="G" result="d"/>
      <feGaussianBlur in="d" stdDeviation="20 0"/></filter></defs>
    <text class="vi-g" x="260" y="252" font-size="720" fill="#4b7bf0" style="letter-spacing:-.03em" filter="url(#vi-dsp-${uid})">Быстро</text></svg>`);
  const bigT = big.querySelector("text"), bigD = big.querySelector("feDisplacementMap"), bigB = big.querySelector("feGaussianBlur");
  const l8 = line(flt, [["Быстро", "g", 86, 600], ["и", "g", 86, 600], ["удобно", "g", 86, 600]]);
  l8.box.style.color = "#4b7bf0";
  // S9 · «Без лимитов. / Максимум качества.» on white, the dot becomes a line
  const dot9 = mk(flt, "i", "vi-dot"), vline = mk(flt, "div", "vi-a vi-vline");
  const l9a = line(flt, [["Без", "g", 66], ["лимитов.", "s", 76]]), l9b = line(flt, [["Максимум", "s", 76], ["качества.", "g", 66]]);
  l9a.sp[1].style.marginLeft = l9b.sp[1].style.marginLeft = "16px";
  // (the reference's falling-cards bar is cut — Dima)
  // S11 · objects and letters «без / границ»
  // objects stand around the words at different depths (Dima: around, not in a row; real 3D) — m: around the words,
  // f: big and blurred in front, b: small and soft behind. [kind, x, y, scale, plane, enters at (reference clock)]
  const SZ = { sph: 80, sphs: 80, pill: 92, ring: 78, arc: 80, plus: 74 }, TS = { t5: [70, 54], t1: [76, 56], t3: [76, 56] };
  const OBJ = [
    ["t5", -500, -215, 1, "m", 19.86], ["pill", -250, -275, .95, "m", 20.0], ["t1", 20, -292, .8, "m", 19.94],
    ["arc", 275, -245, 1, "m", 19.8], ["ring", 520, -160, .95, "m", 20.1], ["sphs", 535, 115, 1, "m", 19.9],
    ["t3", 330, 272, .8, "m", 20.04], ["plus", 25, 288, .85, "m", 20.14], ["sph", -330, 240, .8, "m", 20.0],
    ["ring", -560, 35, .7, "m", 20.22],
    ["sphs", -610, 370, 2.6, "f", 20.08], ["arc", 640, -400, 2.3, "f", 20.5], ["pill", 770, 170, 3.0, "f", 21.36],
    ["sph", 205, -150, .42, "b", 19.92], ["ring", -165, -165, .46, "b", 20.2], ["arc", 290, 165, .48, "b", 20.38],
  ].map(([k, x, y, s, pl, t0], i) => {
    const o = mk(flt, "div", "vi-a vi-o");
    let b;
    if (TS[k]) { b = mk(o, "b", "vi-tile vi-" + k); b.style.width = TS[k][0] + "px"; b.style.height = TS[k][1] + "px"; }
    else b = obj3(o, k, SZ[k], k === "arc" ? PAL.pink : PAL.blue, "vi-o3b");
    return { o, b, k, x, y, s, pl, t0, i, d3: !TS[k] };
  });
  const l11a = line(flt, [..."без"].map((c) => [c, "g", 84])), l11b = line(flt, [..."границ"].map((c) => [c, "g", 84]));
  // S12 · final: the mark draws again, then the «VG» wordmark joins it (no «Download now» — Dima)
  const M2 = mkMark();
  const l12 = line(flt, [["V", "g", 104, 600], ["G", "g", 104, 600]], "vi-wm");

  /* ===== fonts → measure ===== */
  if (document.fonts && document.fonts.load) {
    await Promise.race([Promise.all([document.fonts.load('500 64px "VG Onest"', "Новая"), document.fonts.load('600 64px "VG Onest"', "остались"),
      document.fonts.load('italic 400 64px "VG Serif"', "эра")]).catch(() => {}), new Promise((r) => setTimeout(r, 2500))]);
  }
  const wd = (e) => e.offsetWidth;

  /* ===== timeline ===== */
  R(bg, { bgw: 0 }, { c: false, tf: false });
  A(bg, 9.48, 0, { bgw: 1 }); A(bg, 10.80, 0, { bgw: 0 }); A(bg, 14.20, 0, { bgw: 1 }); A(bg, CUT, 0, { bgw: 0 });
  R(cam, { x: 0, y: 0, s: 1 }, { c: false });
  const light = (t) => (t >= 9.48 && t < 10.8) || (t >= 14.2 && t < CUT);
  E.each((t) => {            // constant gentle float (separate wrapper, outside the camera moves)
    flt.style.transform = `translate3d(${(3.2 * Math.sin(t * .52)).toFixed(2)}px,${(2.6 * Math.sin(t * .37 + 1)).toFixed(2)}px,0) rotate(${(.12 * Math.sin(t * .29)).toFixed(3)}deg)`;
    root.classList.toggle("light", light(t));
  });

  // ---------- S1 · 0.00–3.30 · «Новая • эра» — №253 «Пурпурная точка растёт в шестиугольник…» (морф точки)
  //            + №148 «Маркеры выделения и фигуры…» (синяя плашка выделения)
  const W1 = wd(a1), W2 = wd(a2), G0 = 22, T1w = W1 + G0 + W2, DY = 12;
  R(l1.box, { o: 0 }); A(l1.box, 0, 0, { o: 1 }); A(l1.box, 3.30, 0, { o: 0 });
  R(a1, { o: 0, w: W1 }, { c: false }); R(a2, { o: 0, w: 0, ml: 0 }, { c: false });
  A(a1, .40, .32, { o: [0, 1], b: [6, 0], y: [10, 0] }, "o3");
  A(a2, .86, .28, { w: [0, W2], ml: [0, G0] }, "o4"); A(a2, .88, .34, { o: [0, 1], b: [9, 0], x: [16, 0] }, "o3");
  A(a2, 1.28, .22, { ml: G0 + 48 }, "io3"); A(a2, 2.44, .24, { ml: G0 }, "o4");
  A(a1, 2.94, .08, { o: 0, b: 5 }, "o2"); A(a1, 2.94, .16, { w: 0 }, "o4"); A(a2, 2.94, .16, { ml: 0 }, "o4");
  R(sel, { sx: 0 }, { c: false }); A(sel, 3.00, .2, { sx: 1 }, "o3");
  md._pal = ["#4a6cff", "#6a4bff", "#c6ff3a", "#ff5a1e"];
  R(md, { o: 0, w: 9, h: 9, rad: 4.5, col: 0, x: 0, y: DY, s: 1 });
  const xg = -T1w / 2 + W1 + G0 / 2;
  A(md, 0, .1, { o: [0, 1], s: [.2, 1] }, "bk"); A(md, .14, .12, { s: 0 }, "i2"); A(md, .26, 0, { o: 0 });
  A(md, .56, 0, { x: W1 / 2 + 14, o: 1, s: 0 }); A(md, .56, .14, { s: 1 }, "bk"); A(md, .74, .1, { s: 0 }, "i2");
  A(md, 1.0, 0, { x: T1w / 2 + 15 }); A(md, 1.0, .12, { s: 1 }, "bk");
  A(md, 1.1, .22, { x: xg }, "io3"); A(md, 1.1, .11, { y: DY - 50 }, "o2"); A(md, 1.21, .11, { y: DY }, "i2");
  [[1.48, { w: 18, h: 18, rad: 9, col: 1, r: 0 }], [1.62, { w: 16, h: 16, rad: 3, col: 1 }], [1.74, { r: 28 }],
   [1.86, { w: 15, h: 15, rad: 2, col: 2, r: 45 }], [1.98, { r: 90 }], [2.10, { w: 4.5, h: 21, rad: 2.2, col: 2, r: 118 }],
   [2.22, { w: 21, h: 4.5, rad: 2.2, col: 3, r: 180 }], [2.34, { w: 9, h: 9, rad: 4.5, col: 0, r: 180 }]]
    .forEach(([t, p]) => A(md, t, .09, p, "o3"));
  A(md, 2.44, .12, { s: .45 }, "i2"); A(md, 2.5, .08, { o: 0 }, "l");
  A(cam, 0, 2.9, { s: 1.035 }, "s"); A(cam, 3.30, 0, { s: 1 });

  // ---------- S2 · 3.40–4.70 · «Но рамки остались.» — №610 «Заголовок рассыпается в код и схлопывается…» (слова сходятся из фокуса)
  const [b1, b2] = l2.sp;
  b1._pal = ["#3a54c8", "#8c90a3", "#f2f3f7"]; b2._pal = ["#5b88ff", "#a9adbd", "#f2f3f7"];
  R(l2.box, { o: 0, s: 1 }); A(l2.box, 3.40, 0, { o: 1 });
  A(l2.box, 4.62, .3, { o: 0, b: 7, s: 1.14 }, "i2");
  R(b1, { o: 0, x: 44, b: 10, col: 0 }, { c: false }); R(b2, { o: 0, x: 64, b: 8, col: 0, ml: 18 }, { c: false });
  A(b1, 3.42, .16, { o: .55 }, "o2"); A(b1, 3.42, .28, { x: -36, b: 3 }, "o3");
  A(b1, 3.70, .38, { x: 0 }, "o4"); A(b1, 3.72, .32, { b: 0, o: 1 }, "o3"); A(b1, 3.75, .18, { col: 1 }, "io2"); A(b1, 3.93, .2, { col: 2 }, "io2");
  A(b2, 3.66, .08, { o: 1 }, "o2"); A(b2, 3.66, .3, { b: 0 }, "o3"); A(b2, 3.66, .42, { x: 0 }, "o4");
  A(b2, 3.80, .16, { col: 1 }, "io2"); A(b2, 3.96, .18, { col: 2 }, "io2");
  A(cam, 3.40, 1.25, { s: 1.04 }, "s"); A(cam, 4.65, .6, { s: 1.25 }, "i3"); A(cam, 5.50, 0, { s: 1 });

  // ---------- S3 · 4.40–5.60 · fly through the glowing pentagon — №23 «Камера ныряет через два красных кольца-мишени…»
  R(sq1, { o: 0, y: 600, s: .42, b: 14 }); A(sq1, 4.34, .2, { o: 1 }, "o2"); A(sq1, 4.34, .3, { y: 250, s: .62, b: 6 }, "o4");
  A(sq1, 4.60, .32, { s: 9, y: 30, b: 14 }, "i3"); A(sq1, 4.80, .18, { o: 0 }, "s");
  R(sq2, { o: 0, s: 1.1, y: 20, b: 6 }); A(sq2, 5.18, .1, { o: 1 }, "o2"); A(sq2, 5.2, .3, { s: 9, b: 14 }, "i3"); A(sq2, 5.38, .14, { o: 0 }, "s");
  R(tun, { o: 0 }, { c: false, tf: false }); A(tun, 4.70, .22, { o: 1 }, "s"); A(tun, 5.46, .16, { o: 0 }, "s");
  R(tun2, { o: 0 }, { c: false, tf: false }); A(tun2, 5.24, .2, { o: 1 }, "s"); A(tun2, 5.50, .16, { o: 0 }, "s");

  // ---------- S4 · 5.50–7.95 · big words on a grey light come in one by one, left to right, in one straight row; the light
  //            dims as they pull back; then small sharp words that leave one by one — №19 «Обложка… проявляется в фокусе…»
  //            (перевод фокуса) + №261 «Красная точка превращается в знак Replit» (слова гаснут на месте)
  R(lens, { o: 0 }, { c: false, tf: false }); A(lens, 5.46, .2, { o: 1 }, "s"); A(lens, 6.22, .46, { o: 0 }, "io2");
  R(lens2, { o: 0 }, { c: false, tf: false }); A(lens2, 5.56, .3, { o: 1 }, "o2"); A(lens2, 5.9, .4, { o: 0 }, "io2");
  R(dim, { o: 0 }, { c: false, tf: false }); A(dim, 5.92, .4, { o: .8 }, "io2"); A(dim, 6.52, .3, { o: 0 }, "s");
  R(l4.box, { o: 0, s: 1.1, b: 2.6 }); A(l4.box, 5.58, 0, { o: 1 }); A(l4.box, 5.58, 1.1, { s: .94 }, "o3");
  A(l4.box, 5.58, .7, { b: .8 }, "o2"); A(l4.box, 6.24, .4, { o: 0, b: 4 }, "io2");
  l4.sp.forEach((s, i) => {
    R(s, { o: 0, x: 40, b: 12, ml: i ? 26 : 0 }, { c: false });
    A(s, 5.60 + i * .09, .22, { o: 1 }, "o2"); A(s, 5.60 + i * .09, .55, { x: 0, b: 0 }, "o4");
  });
  const W5 = l5.sp.map(wd);
  R(l5.box, { o: 0, b: 3 }); A(l5.box, 6.72, .4, { o: 1, b: 0 }, "o2");
  l5.sp.forEach((s, i) => R(s, { w: W5[i], ml: i && i < 4 ? 13 : 0, o: 1 }, { c: false }));
  [[2, 7.46], [1, 7.60], [0, 7.74]].forEach(([i, t]) => {
    A(l5.sp[i], t, .11, { o: 0, b: 4 }, "s"); A(l5.sp[i], t + .02, .2, { w: 0, ml: 0 }, "io3");
  });
  A(l5.sp[3], 7.76, .17, { ml: 0 }, "o3");
  A(l5.sp[3], 7.88, .07, { o: 0 }, "o2"); A(l5.sp[3], 7.90, .14, { w: 0 }, "o3");
  A(l5.sp[4], 7.94, 0, { o: 0 }); A(l5.box, 7.95, 0, { o: 0 });

  // ---------- S5 · 7.94–9.48 · the period leaves as a dot, lands where the rings merge and two pens draw the logo; it
  //            then flies into the card's corner — №261 «Красная точка превращается в знак Replit и оседает в логотип»
  const drawMark = (M, t0, s0, d = .42) => {
    R(M.m, { o: 0, x: 0, y: 0, s: s0 }); A(M.m, t0, 0, { o: 1 });
    M.rv.forEach((e) => {
      R(e, { dr: 0 }, { c: false, tf: false, fx: { dr: (el, v) => { el.style.strokeDashoffset = (1.02 * (1 - v)).toFixed(4); } } });
      A(e, t0, d, { dr: 1 }, "io2");
    });
    R(M.fl, { fo: 0 }, { c: false, tf: false, fx: { fo: (el, v) => el.setAttribute("opacity", v.toFixed(3)) } });
    A(M.fl, t0 + d - .03, .05, { fo: 1 }, "l");          // the exact outline settles in (fillets the pens' width may miss)
  };
  const S5 = .56, MX = -Math.SQRT2 / Math.hypot(1 / MK.a, 1 / MK.b);   // the mark's size here; the merge point's x
  dot5.style.color = "#fff";
  R(dot5, { o: 0, x: 1, y: 12, w: 8, h: 8, rad: 4 });
  A(dot5, 7.94, 0, { o: 1 }); A(dot5, 7.96, .08, { x: MX * S5, y: .3 * S5, w: 11, h: 11, rad: 5.5 }, "io3"); A(dot5, 8.04, .06, { o: 0 }, "l");
  drawMark(M1, 8.04, S5);
  A(M1.m, DROP, .07, { s: S5 * 1.054 }, "o2"); A(M1.m, DROP + .07, .5, { s: S5 }, "sp"); A(M1.m, 8.6, .68, { y: -4 }, "s");
  A(M1.m, 9.28, .2, { x: 162.5, y: -28.6, s: .2328 }, "io3"); A(M1.m, 9.48, 0, { o: 0 });   // → the card's corner mark (48px, card at .97)
  R(glow, { o: 0 }, { c: false, tf: false });
  A(glow, 6.45, .5, { o: .85 }, "io2"); A(glow, DROP, .08, { o: 1 }, "o2"); A(glow, DROP + .1, .7, { o: .8 }, "o2"); A(glow, 9.48, 0, { o: 0 });
  A(glow, CUT, 0, { o: .5 }); A(glow, CUT, .5, { o: .92 }, "o2"); A(glow, 22.3 - SHIFT, 1.2, { o: .7 }, "s");
  A(glow, 23.9 - SHIFT, .6, { o: .45 }, "s"); A(glow, 24.72 - SHIFT, .3, { o: .9 }, "o2"); A(glow, 25.9 - SHIFT, 1.0, { o: 1 }, "s"); A(glow, 25.0, .6, { o: .3 }, "s");
  const [g1, g2] = glow.children;
  E.each((t) => {
    g1.style.transform = `translate3d(${(4 * Math.sin(t * .55)).toFixed(2)}%,${(2 * Math.sin(t * .4)).toFixed(2)}%,0) scale(${(1 + .04 * Math.sin(t * .7)).toFixed(3)})`;
    g2.style.transform = `translate3d(${(-3.5 * Math.sin(t * .47 + 1)).toFixed(2)}%,${(1.6 * Math.sin(t * .33 + 2)).toFixed(2)}%,0)`;
  });

  // ---------- S6 · 9.48–10.80 · typed prompt on white — №12 «Форма настроек, имя агента и промпт печатаются, наезд на текст»
  R(card, { o: 0, s: .97 }); A(card, 9.48, 0, { o: 1 }); A(card, 9.48, 1.32, { s: 1.07 }, "io2"); A(card, 10.80, 0, { o: 0 });
  R(ct, { n: 0 }, { c: false, tf: false, fx: { n: (e, v) => { e.textContent = "Создавай".slice(0, Math.floor(v + 1e-3)); } } });
  A(ct, 9.50, .38, { n: [0, 8] }, "l");
  E.each((t) => { caret.style.opacity = t < 9.92 ? "1" : (.5 + .5 * Math.cos((t - 9.92) * Math.PI * 2 / .9)).toFixed(3); });

  // ---------- S7 · 10.80–14.20 · black grid with results, pan to the next cell — №257 «Редактор отъезжает к сетке 3x3 вариантов…»
  //            + №600 «Счётчик растёт… сетка» (счётчик)
  R(board, { o: 0 }); A(board, 10.80, 0, { o: 1 }); A(board, 14.20, 0, { o: 0 });
  R(grid, { x: 0, y: 0 });
  const Wb1 = wd(bw1), Wb2 = wd(bw2);
  R(bw1, { x: -300 + Wb1 / 2, y: 50, o: 1 }); A(bw1, 10.80, .34, { y: [62, 50], b: [5, 0] }, "o4");
  R(bm1, { x: 150, y: -88, s: 1, o: 1 }); R(bi1, { x: -445, y: -20 }); R(bi2, { x: -470, y: 228 });
  [[T1, -90, -232, 11.22], [T2, -640, -200, 11.32], [T3, 336, 250, 11.40], [T4, 1040, 680, 12.96]].forEach(([e, x, y, t]) => {
    R(e, { x, y, o: 0, s: .86, b: 6 }); A(e, t, .34, { o: 1, s: 1, b: 0 }, "o4");
  });
  R(bw2, { x: 850 - Wb2 / 2, y: 512, o: 0, b: 6 }); A(bw2, 12.80, .36, { o: 1, b: 0, x: [880 - Wb2 / 2, 850 - Wb2 / 2] }, "o4");
  R(bm2, { x: 548, y: 372, s: 0 }); A(bm2, 12.70, .22, { s: 1 }, "bk");
  R(bi3, { x: 548, y: 662, o: 0 }); A(bi3, 12.86, .2, { o: 1 }, "o2");
  R(num, { x: 1010 - 120, y: 248, o: 0, n: 0 }, { fx: { n: (e, v) => { e.textContent = "$" + Math.round(v * 48920).toLocaleString("ru-RU") + ",00"; } } });
  A(num, 12.24, .16, { o: 1 }, "o2"); A(num, 12.30, .62, { n: [0, 1] }, "o3");
  R(tag, { x: 986, y: 386, s: 0 }); A(tag, 13.04, .22, { s: 1 }, "bk");
  R(P1, { x: 220, y: 600, o: 0, s: .8, ax: 30, ay: -40, az: 10 }); A(P1, 12.16, .24, { o: 1 }, "o2"); A(P1, 12.16, .8, { x: 372, y: 520, s: 1 }, "o4");
  R(P2, { x: 180, y: 760, o: 0, s: .8, ax: -20, ay: 30, az: -15 }); A(P2, 12.3, .24, { o: 1 }, "o2"); A(P2, 12.3, .8, { x: 306, y: 656, s: 1 }, "o4");
  A(P1, 12.16, 2.1, { ay: 220, ax: 60, az: 40 }, "o2"); A(P2, 12.3, 2.0, { ay: -200, ax: 40, az: -50 }, "o2");
  R(RG, { x: -150, y: 470, o: 0, s: .85, ax: 60, ay: -30, az: 0 }); A(RG, 11.10, .3, { o: 1 }, "o2"); A(RG, 11.10, 1.0, { y: 318, s: 1 }, "o4");
  A(RG, 11.10, 3.1, { ax: 15, ay: 250, az: 30 }, "o2");
  E.post(() => { for (const o of O3) { let v = true;               // redraw the 3D objects that are on screen
    for (let e = o.box; e && e !== root; e = e.parentElement) if (e.style.visibility === "hidden") { v = false; break; }
    if (v) o.draw(); } });
  A(cam, 10.80, 0, { s: 1, x: 0, y: 0 }); A(cam, 10.80, 1.2, { s: 1.035 }, "io2");
  A(cam, 12.0, .75, { x: -600, y: -432, s: 1 }, "io3"); A(cam, 12.75, 1.45, { s: 1.04 }, "o2"); A(cam, 14.20, 0, { x: 0, y: 0, s: 1 });

  // ---------- S8 · 14.20–16.80 · the giant word slides through, snaps small — №55 «Камера пробивает заголовок и влетает в огромное Lyria»
  R(big, { o: 0 }); A(big, 14.30, 0, { o: 1 }); A(big, 15.08, 0, { o: 0 });
  R(bigT, { tx: 260, ds: 34, mb: 40 }, { c: false, tf: false, fx: {
    tx: (e, v) => e.setAttribute("x", v.toFixed(1)), ds: (e, v) => bigD.setAttribute("scale", v.toFixed(2)),
    mb: (e, v) => bigB.setAttribute("stdDeviation", `${v.toFixed(2)} 0`) } });
  A(bigT, 14.30, .78, { tx: -1880 }, "o2"); A(bigT, 14.30, .5, { mb: 6 }, "o3"); A(bigT, 14.80, .28, { mb: 2 }, "o2"); A(bigT, 14.30, .78, { ds: 9 }, "o2");
  const [c1, c2, c3] = l8.sp, Wc2 = wd(c2), Wc3 = wd(c3);
  R(l8.box, { o: 0 }); A(l8.box, 15.08, 0, { o: 1 }); A(l8.box, 16.62, .14, { o: 0, b: 5 }, "i2");
  R(c1, { sk: -18, sx: 1.35, b: 7 }, { c: false }); A(c1, 15.08, .28, { sk: 0, sx: 1, b: 0 }, "o4");
  R(c2, { o: 0, w: 0, ml: 0, b: 6 }, { c: false }); A(c2, 15.40, .22, { w: Wc2, ml: 22 }, "o4"); A(c2, 15.42, .2, { o: 1, b: 0 }, "o3");
  R(c3, { o: 0, w: 0, ml: 0, b: 10, x: 60 }, { c: false }); A(c3, 15.58, .3, { w: Wc3, ml: 22 }, "o4"); A(c3, 15.58, .34, { o: 1, b: 0, x: 0 }, "o4");
  A(c2, 16.58, .2, { ml: 46 }, "o3"); A(c3, 16.58, .2, { ml: 46 }, "o3");

  // ---------- S9 · 16.80–18.29 · white: dot, two lines, the dot becomes a line — №113 «Сетка точек под заголовком очищается до одной зелёной точки»
  dot9._pal = ["#4a6cff"]; dot9.style.color = "#4a6cff";
  R(dot9, { o: 0, x: 0, y: -12, w: 15, h: 15, rad: 7.5, s: .3 });
  A(dot9, 16.80, .14, { o: 1, s: 1 }, "bk"); A(dot9, 16.92, .2, { x: -330, y: -46 }, "io3"); A(dot9, CUT, 0, { o: 0 });
  vline.style.height = "300px";
  R(vline, { o: 0, x: -330, y: -38 + 150, sy: 0 }); A(vline, 17.98, 0, { o: 1 }); A(vline, 17.98, .3, { sy: 1 }, "o3"); A(vline, CUT, 0, { o: 0 });
  const L9 = [[l9a, -36], [l9b, 46]];
  L9.forEach(([l, y], j) => {
    const Wl = wd(l.box);
    R(l.box, { x: -300 + Wl / 2, y, o: 1 }); A(l.box, 17.30, .76, { y: y - 10 }, "o2"); A(l.box, 18.04, .25, { y: y - 58 }, "i2");
    A(l.box, CUT, 0, { o: 0 });
    l.sp.forEach((s, i) => {
      s._pal = ["#a8adba", "#14161c"];
      R(s, { o: 0, b: 8, x: 26, col: 0 }, { c: false });
      const t = 17.08 + j * .12 + i * .05;
      A(s, t, .36, { o: 1, b: 0, x: 0 }, "o4"); A(s, 17.32, .55, { col: 1 }, "io2");
    });
  });
  A(dot9, 17.32, .5, { y: -56 }, "o2"); A(dot9, 18.04, .25, { y: -104 }, "i2");
  A(vline, 18.04, .25, { y: -104 + 150 + 8 }, "i2");

  // ---------- S11 · 18.29–21.50 · straight from white into the wall: objects drift in, letters fly together «без / границ»
  //            — №589 «Буквы складывают Every morning…» (the reference's entry is in the cut bar, so it starts on the cut)
  OBJ.forEach((d) => {
    const fg = d.pl === "f", bgp = d.pl === "b", ss = d.s * (d.pl === "m" ? 1.45 : 1), t0 = TW(d.t0);
    const bl = fg ? 13 : bgp ? 3 : 0;                      // each comes in from further out and nearer the camera, then settles
    R(d.o, { x: d.x * (fg ? 1.3 : 1.55), y: d.y * (fg ? 1.3 : 1.55) + (fg ? 120 : 0), s: ss * 1.5, o: 0, b: bl + 6 });
    A(d.o, t0, .22, { o: fg ? .9 : bgp ? .55 : 1 }, "o2");
    A(d.o, t0, .95, { x: d.x, y: d.y, s: ss }, "o4"); A(d.o, t0, .7, { b: bl }, "o3");
    if (fg) { A(d.o, t0 + 1.0, 1.1, { x: d.x * 1.45, y: d.y * 1.2 + 160, o: 0 }, "i2"); }
    else {                                                 // the ring of objects draws back around the words, then fades
      A(d.o, 22.30 - SHIFT + d.i * .03, 1.2, { s: ss * .36, x: d.x * .6, y: d.y * .52, b: 3.5 }, "io3");
      A(d.o, 23.50 - SHIFT + d.i * .02, .45, { o: 0 }, "s");
    }
  });
  E.each((t) => { OBJ.forEach((d) => {
    const i = d.i, fy = 7 * Math.sin(t * 1.1 + i * 1.7), fx = 5 * Math.sin(t * .7 + i * 2.3);
    if (d.d3) {                                            // slow tumble in 3D; pills lean so their turn shows
      d.b.style.transform = `translate3d(${fx.toFixed(2)}px,${fy.toFixed(2)}px,0)`;
      d.b._o3.rot[0] = (d.k === "pill" ? 50 : 22) * Math.sin(t * .6 + i) + (d.k === "ring" ? 35 : 0);
      d.b._o3.rot[1] = i * 47 + t * (i % 2 ? 42 : -38);
      d.b._o3.rot[2] = (d.k === "pill" ? 32 : 0) + 14 * Math.sin(t * .45 + i * 2);
    } else d.b.style.transform = `perspective(520px) translate3d(${fx.toFixed(2)}px,${fy.toFixed(2)}px,0) rotateY(${(24 * Math.sin(t * .62 + i)).toFixed(2)}deg) rotateX(${(14 * Math.sin(t * .5 + i * 1.3)).toFixed(2)}deg) rotate(${(6 * Math.sin(t * .8 + i)).toFixed(2)}deg)`;
  }); });
  const LETTERS = [];
  [[l11a, -180, -22, [[20.05, -520, -300], [20.55, 0, -440], [20.85, 470, 260]]],
   [l11b, -88, 58, [[20.25, -380, 360], [20.70, 520, -210], [21.00, -80, 470], [20.40, 0, -470], [21.15, 600, 40], [20.95, -560, 90]]]]
    .forEach(([l, left, y, fl]) => {
      const Wl = wd(l.box);
      R(l.box, { x: left + Wl / 2, y, o: 1, s: 1 }); A(l.box, 23.82 - SHIFT, .2, { s: .86, o: 0 }, "i2");
      l.sp.forEach((s, i) => {
        const t = TL(fl[i][0]), [, dx, dy] = fl[i];
        R(s, { o: 0, x: dx, y: dy, b: 10 }, { c: false });
        A(s, t, .12, { o: 1 }, "o2"); A(s, t, .56, { x: 0, y: 0 }, "o4"); A(s, t, .5, { b: 0 }, "o3");
        const gh = [0, 1, 2].map(() => { const g = mk(l.box, "span", "vi-g vi-ghost"); g.textContent = s.textContent; g.style.fontSize = s.style.fontSize;
          g.style.left = s.offsetLeft + "px"; g.style.top = s.offsetTop + "px"; g.style.opacity = "0"; return g; });
        LETTERS.push({ s, gh, t });
      });
    });
  E.each((t) => {
    for (const L of LETTERS) {
      const on = t > L.t && t < L.t + .7;
      L.gh.forEach((g, j) => {
        if (!on) { if (g.style.opacity !== "0") g.style.opacity = "0"; return; }
        const d = .028 * (j + 1), x0 = E.val(L.s, "x", t), y0 = E.val(L.s, "y", t), x = E.val(L.s, "x", t - d), y = E.val(L.s, "y", t - d);
        const sp = Math.min(1, Math.hypot(x - x0, y - y0) / 40);
        g.style.opacity = (sp * [.42, .26, .13][j] * Math.min(1, (t - L.t) / .12)).toFixed(3);
        g.style.transform = `translate3d(${x.toFixed(1)}px,${y.toFixed(1)}px,0)`;
        g.style.filter = `blur(${(2 + j * 2).toFixed(0)}px)`;
      });
    }
  });

  // ---------- S12 · 21.69–25.60 · the mark draws again at the centre; on the reference's wordmark hit it steps left and
  //            «VG» comes out beside it, like the reference's lockup; the light breathes, then it all settles back and fades
  //            (no «Download now») — №15 «Глянцевый шар сжимается в диск, слова складываются в логотип»
  const T12 = 24.0 - SHIFT, S12 = .8, S12b = .66, GAP = 40;
  drawMark(M2, T12, S12);
  const Wwm = wd(l12.box), Wlk = 200 * S12b + GAP + Wwm, MXb = -Wlk / 2 + 100 * S12b;
  const TXb = Wlk / 2 - Wwm / 2;
  A(M2.m, T12 + .72, .7, { x: MXb, s: S12b }, "o4");
  R(l12.box, { x: TXb, y: -1, o: 1, s: 1 });
  l12.sp.forEach((s, i) => {
    R(s, { o: 0, x: -34, b: 8, ml: i ? -3 : 0 }, { c: false });
    A(s, T12 + .78 + i * .07, .16, { o: 1 }, "o2"); A(s, T12 + .78 + i * .07, .55, { x: 0, b: 0 }, "o4");
  });
  A(M2.m, 25.0, .55, { x: MXb * .886, s: S12b * .886, o: 0, b: 6 }, "io3");
  A(l12.box, 25.0, .55, { x: TXb * .886, s: .886, o: 0, b: 6 }, "io3");
  A(cam, T12, 0, { x: 0, y: 0, s: 1 }); A(cam, T12 + .72, 2.6, { s: 1.045 }, "s"); A(cam, 25.0, .55, { s: .97 }, "io3");

  E.fin();

  /* ---------- playback ---------- */
  const skip = mk(root, "button", "vi-skip"); skip.type = "button"; skip.textContent = "Пропустить";
  let done = false, raf = 0, music = null, finish = null;
  const end = (skipped) => {
    if (done) return; done = true; cancelAnimationFrame(raf);
    window.removeEventListener("keydown", onKey, true);
    if (music) music.stop(skipped ? .45 : 2.2);
    if (ro) ro.disconnect();
    if (finish) finish(skipped);
  };
  const onKey = (e) => { if (["Escape", "Enter", " "].includes(e.key)) { e.preventDefault(); end(true); } };
  E.render(0);
  return {
    root, dur: DUR, render: (t) => E.render(t),
    play() {
      return new Promise(async (res) => {
        finish = res;
        root.addEventListener("click", () => end(true));
        window.addEventListener("keydown", onKey, true);
        if (opt.audio !== false) {
          music = await Track(opt.track === undefined ? "/api/setup/intro-audio" : opt.track);
          if (music && !(await music.start())) music = null;
          if (!music) { music = Music(); if (music) await music.start(); }
        }
        const p0 = performance.now();
        setTimeout(() => skip.classList.add("on"), 1200);
        const tick = () => {
          if (done) return;
          const t = music && music.running() ? music.t() : (performance.now() - p0) / 1000;
          E.render(Math.max(0, Math.min(t, DUR)));
          if (t >= DUR) { end(false); return; }
          raf = requestAnimationFrame(tick);
        };
        raf = requestAnimationFrame(tick);
      });
    },
    stop: () => end(true),
  };
}

/* ====================== Dima's own soundtrack, if this machine has one (never shipped) ====================== */
const TRACK_GAIN = 0.28;          // 2026-12-07: was 0.8 — "music is way too loud" (≈ −9 dB)
async function Track(url) {
  const AC = window.AudioContext || window.webkitAudioContext;
  if (!AC || !url) return null;
  let data;
  try {
    const r = await Promise.race([fetch(url, { cache: "no-store" }), new Promise((_, no) => setTimeout(() => no(new Error("slow")), 2500))]);
    if (!r.ok) return null;
    data = await r.arrayBuffer();
  } catch (e) { return null; }
  let ac, buf;
  try { ac = new AC(); } catch (e) { return null; }
  try { buf = await new Promise((ok, no) => { const p = ac.decodeAudioData(data, ok, no); if (p && p.catch) p.catch(no); }); }
  catch (e) { try { ac.close(); } catch (_) { /* gone */ } return null; }
  const g = ac.createGain(); g.gain.value = 0.0001; g.connect(ac.destination);
  let base = 0;
  return {
    async start() {
      try { await Promise.race([ac.resume(), new Promise((r) => setTimeout(r, 400))]); } catch (e) { /* stays suspended */ }
      if (ac.state !== "running") { try { ac.close(); } catch (e) { /* gone */ } return false; }
      const src = ac.createBufferSource(); src.buffer = buf; src.connect(g);
      base = ac.currentTime + 0.05; src.start(base);
      g.gain.setValueAtTime(0.0001, ac.currentTime); g.gain.exponentialRampToValueAtTime(TRACK_GAIN, base + 0.02);
      return true;
    },
    running: () => ac.state === "running" && base > 0,
    t: () => ac.currentTime - base,
    stop(fade = 0.5) {
      const n = ac.currentTime;
      try { g.gain.cancelScheduledValues(n); g.gain.setValueAtTime(Math.max(0.0001, g.gain.value), n); g.gain.exponentialRampToValueAtTime(0.0001, n + fade); } catch (e) { /* closed */ }
      setTimeout(() => { try { ac.close(); } catch (e) { /* gone */ } }, (fade + 0.3) * 1000);
    },
  };
}

/* ====================== music: ours, ~104 BPM, D minor, synthesized on the fly ====================== */
function Music(offline) {
  const AC = window.AudioContext || window.webkitAudioContext;
  let ac = offline;
  if (!ac) {
    if (!AC) return null;
    try { ac = new AC(); } catch (e) { return null; }
  }
  const G = (v = 1) => { const g = ac.createGain(); g.gain.value = v; return g; };
  const master = G(0.0001), comp = ac.createDynamicsCompressor();
  comp.threshold.value = -18; comp.knee.value = 12; comp.ratio.value = 3.5; comp.attack.value = 0.003; comp.release.value = 0.25;
  master.connect(comp); comp.connect(ac.destination);
  const lp = ac.createBiquadFilter(); lp.type = "lowpass"; lp.frequency.value = 18000; lp.Q.value = 0.6;
  const mus = G(1); mus.connect(lp); lp.connect(master);
  const pad = G(1); pad.connect(mus);
  const sfx = G(0.9); sfx.connect(master);
  const NB = ac.createBuffer(1, ac.sampleRate * 2, ac.sampleRate);
  { const d = NB.getChannelData(0); let s = 7; for (let i = 0; i < d.length; i++) { s = (s * 16807) % 2147483647; d[i] = s / 1073741823.5 - 1; } }
  const impulse = (sec) => {
    const n = Math.floor(ac.sampleRate * sec), b = ac.createBuffer(2, n, ac.sampleRate);
    for (let c = 0; c < 2; c++) { const d = b.getChannelData(c); let s = 11 + c * 7; for (let i = 0; i < n; i++) { s = (s * 16807) % 2147483647; d[i] = (s / 1073741823.5 - 1) * Math.pow(1 - i / n, 2.8); } }
    return b;
  };
  const rev = ac.createConvolver(); rev.buffer = impulse(2.8); const revOut = G(0.32); rev.connect(revOut); revOut.connect(master);
  const dly = ac.createDelay(1.5); dly.delayTime.value = BEAT * 0.75;
  const fb = G(0.3), dlp = ac.createBiquadFilter(); dlp.type = "lowpass"; dlp.frequency.value = 2800;
  dly.connect(dlp); dlp.connect(fb); fb.connect(dly); const dOut = G(0.45); dlp.connect(dOut); dOut.connect(master); dOut.connect(rev);
  const out = (node, bus, r = 0, d = 0) => {
    node.connect(bus);
    if (r) { const g = G(r); node.connect(g); g.connect(rev); }
    if (d) { const g = G(d); node.connect(g); g.connect(dly); }
  };
  const mtof = (m) => 440 * Math.pow(2, (m - 69) / 12);
  const env = (g, t, a, peak, d) => { g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(peak, t + a); g.gain.exponentialRampToValueAtTime(0.0001, t + a + d); };
  const noise = (t, d) => { const s = ac.createBufferSource(); s.buffer = NB; s.loop = true; s.start(t, (t * 0.37) % 1.6); s.stop(t + d + 0.05); return s; };
  const filt = (type, f, q = 0.7) => { const b = ac.createBiquadFilter(); b.type = type; b.frequency.value = f; b.Q.value = q; return b; };

  const kick = (t, v = 1) => {
    const o = ac.createOscillator(), g = G(0);
    o.frequency.setValueAtTime(150, t); o.frequency.exponentialRampToValueAtTime(46, t + 0.13);
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(0.9 * v, t + 0.004); g.gain.exponentialRampToValueAtTime(0.0001, t + 0.42);
    o.connect(g); out(g, mus); o.start(t); o.stop(t + 0.45);
    const n = noise(t, 0.01), f = filt("highpass", 2500), ng = G(0); env(ng, t, 0.001, 0.12 * v, 0.012); n.connect(f); f.connect(ng); out(ng, mus);
    pad.gain.cancelScheduledValues(t); pad.gain.setValueAtTime(0.42, t); pad.gain.linearRampToValueAtTime(1, t + 0.3);
  };
  const clap = (t, v = 0.2) => {
    for (let i = 0; i < 3; i++) {
      const tt = t + i * 0.011, n = noise(tt, 0.2), f = filt("bandpass", 1500, 0.9), g = G(0);
      env(g, tt, 0.002, v * (i === 2 ? 1 : 0.55), i === 2 ? 0.16 : 0.02); n.connect(f); f.connect(g); out(g, mus, 0.22);
    }
  };
  const hat = (t, v = 0.045, open = false) => { const n = noise(t, open ? 0.3 : 0.06), f = filt("highpass", 7600), g = G(0); env(g, t, 0.002, v, open ? 0.22 : 0.04); n.connect(f); f.connect(g); out(g, mus); };
  const bass = (t, m, d, v = 0.3) => {
    const o = ac.createOscillator(), s = ac.createOscillator(), f = filt("lowpass", 900, 2), g = G(0);
    o.type = "sawtooth"; o.frequency.value = mtof(m); s.type = "sine"; s.frequency.value = mtof(m);
    f.frequency.setValueAtTime(900, t); f.frequency.exponentialRampToValueAtTime(260, t + d);
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(v, t + 0.008); g.gain.setValueAtTime(v, t + d * 0.7); g.gain.exponentialRampToValueAtTime(0.0001, t + d + 0.06);
    const sg = G(0.9); o.connect(f); f.connect(g); s.connect(sg); sg.connect(g); out(g, mus);
    o.start(t); s.start(t); o.stop(t + d + 0.1); s.stop(t + d + 0.1);
  };
  const chord = (t, notes, d, v = 0.05, cut = 2200) => {
    notes.forEach((m) => [-8, 8].forEach((det) => {
      const o = ac.createOscillator(), f = filt("lowpass", cut, 0.4), g = G(0);
      o.type = "sawtooth"; o.frequency.value = mtof(m); o.detune.value = det;
      g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(v, t + 0.45); g.gain.setValueAtTime(v, t + d); g.gain.exponentialRampToValueAtTime(0.0001, t + d + 1.1);
      o.connect(f); f.connect(g); out(g, pad, 0.5); o.start(t); o.stop(t + d + 1.2);
    }));
  };
  const pluck = (t, m, v = 0.08, d = 0.5, dl = 0.3) => {
    const o = ac.createOscillator(), o2 = ac.createOscillator(), f = filt("lowpass", 4200, 1.2), g = G(0);
    o.type = "triangle"; o2.type = "sawtooth"; o.frequency.value = o2.frequency.value = mtof(m); o2.detune.value = 6;
    f.frequency.setValueAtTime(4200, t); f.frequency.exponentialRampToValueAtTime(700, t + d);
    env(g, t, 0.004, v, d); const g2 = G(0.35); o.connect(f); o2.connect(g2); g2.connect(f); f.connect(g); out(g, sfx, 0.3, dl);
    o.start(t); o2.start(t); o.stop(t + d + 0.1); o2.stop(t + d + 0.1);
  };
  const bell = (t, m, v = 0.05, d = 1.6) => {
    const c = ac.createOscillator(), mo = ac.createOscillator(), mg = G(0), g = G(0), f = mtof(m);
    c.frequency.value = f; mo.frequency.value = f * 3.5;
    mg.gain.setValueAtTime(f * 2.2, t); mg.gain.exponentialRampToValueAtTime(f * 0.05, t + d * 0.6);
    env(g, t, 0.006, v, d); mo.connect(mg); mg.connect(c.frequency); c.connect(g); out(g, sfx, 0.55, 0.15);
    c.start(t); mo.start(t); c.stop(t + d + 0.1); mo.stop(t + d + 0.1);
  };
  const whoosh = (t, d, v = 0.1, f0 = 400, f1 = 3000, q = 1.2) => {
    const n = noise(t, d), f = filt("bandpass", f0, q), g = G(0);
    f.frequency.setValueAtTime(f0, t); f.frequency.exponentialRampToValueAtTime(f1, t + d);
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(v, t + d * 0.62); g.gain.exponentialRampToValueAtTime(0.0001, t + d);
    n.connect(f); f.connect(g); out(g, sfx, 0.3);
  };
  const sub = (t, v = 0.45, f0 = 70, f1 = 32, d = 0.9) => {
    const o = ac.createOscillator(), g = G(0);
    o.frequency.setValueAtTime(f0, t); o.frequency.exponentialRampToValueAtTime(f1, t + d * 0.8);
    env(g, t, 0.006, v, d); o.connect(g); out(g, sfx, 0.1); o.start(t); o.stop(t + d + 0.1);
  };
  const tick = (t, v = 0.04, fq = 3200) => { const n = noise(t, 0.03), f = filt("bandpass", fq, 5), g = G(0); env(g, t, 0.001, v, 0.028); n.connect(f); f.connect(g); out(g, sfx, 0.15); };
  const crash = (t, v = 0.07) => { const n = noise(t, 1.8), f = filt("highpass", 5200), g = G(0); env(g, t, 0.004, v, 1.7); n.connect(f); f.connect(g); out(g, mus, 0.35); };
  const glide = (t, d, f0, f1, v = 0.03) => {
    const o = ac.createOscillator(), g = G(0); o.type = "sine";
    o.frequency.setValueAtTime(f0, t); o.frequency.exponentialRampToValueAtTime(f1, t + d);
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(v, t + d * 0.7); g.gain.exponentialRampToValueAtTime(0.0001, t + d);
    o.connect(g); out(g, sfx, 0.5); o.start(t); o.stop(t + d + 0.05);
  };
  const rise = (t, d, v = 0.08) => { whoosh(t, d, v, 300, 6000, 1.6); glide(t, d, 180, 880, v * 0.35); };

  // ---- the score: `at` is on the reference's clock (the cut bar is dropped, later events move up), `atN` on the film's ----
  const EV = [], atN = (t, f) => EV.push([t, f]);
  const at = (t, f) => { if (t < CUT - .005) atN(t, f); else if (t >= CUT + SHIFT - .005) atN(t - SHIFT, f); };
  const Dm9 = [50, 53, 57, 60, 64], Bb9 = [46, 50, 53, 57, 60], Fma7 = [53, 57, 60, 64], C69 = [48, 52, 55, 57, 62];
  const ROOT = [38, 34, 41, 36], CH = [Dm9, Bb9, Fma7, C69];
  at(0, (w) => chord(w, Dm9, 3.2, 0.03, 1000));
  at(3.45, (w) => chord(w, Bb9, 2.0, 0.035, 1300));
  at(5.55, (w) => chord(w, Fma7, 1.1, 0.04, 520));
  at(6.70, (w) => chord(w, C69, 1.75, 0.04, 1500));
  for (let b = 0; b < 8; b++) {                              // bars from the drop
    const t0 = DROP + b * 4 * BEAT, ci = b % 4;
    if (t0 < 23.9) at(t0, (w) => chord(w, CH[ci], 4 * BEAT - 0.1, 0.045, b === 0 ? 2600 : 2200));
    if (t0 < 23.5) [[0, .45, 0], [1.5, .2, 0], [2, .36, 12], [3, .2, 7], [3.5, .2, 0]].forEach(([k, d, iv]) => {
      at(t0 + k * BEAT, (w) => bass(w, ROOT[ci] + iv, d, 0.28));
    });
  }
  at(bt(28), (w) => chord(w, C69, 4 * BEAT - 0.1, 0.045, 2000));
  [28, 29, 30, 31].forEach((k) => at(bt(k), (w) => bass(w, 36, .5, .24)));
  at(bt(32), (w) => { chord(w, Dm9, 1.6, 0.05, 1800); bass(w, 38, 1.4, 0.26); });
  for (let k = 0; k <= 26; k++) {                            // drums 8.48 → 23.56
    const t = bt(k);
    at(t, (w) => kick(w, k === 0 ? 1.1 : 1));
    if (k >= 4 && k % 2 === 1) at(t, (w) => clap(w));
    if (k >= 2) at(t + BEAT / 2, (w) => hat(w, 0.04, k % 4 === 3));
    if (t >= 14.2) { at(t + BEAT / 4, (w) => hat(w, 0.016)); at(t + 3 * BEAT / 4, (w) => hat(w, 0.016)); }
  }
  [28, 29, 30, 31, 32].forEach((k) => at(bt(k), (w) => kick(w, k === 32 ? 1.05 : 0.9)));
  [29, 31].forEach((k) => at(bt(k), (w) => clap(w, 0.16)));
  [DROP, 14.2, 24.72, bt(32)].forEach((t) => at(t, (w) => crash(w))); atN(CUT, (w) => crash(w));
  at(5.5, (w) => { lp.frequency.setValueAtTime(18000, w); lp.frequency.exponentialRampToValueAtTime(650, w + 0.12); });
  at(6.62, (w) => { lp.frequency.setValueAtTime(650, w); lp.frequency.exponentialRampToValueAtTime(18000, w + 0.5); });
  at(16.56, (w) => { lp.frequency.setValueAtTime(18000, w); lp.frequency.exponentialRampToValueAtTime(820, w + 0.35); });
  atN(CUT - .01, (w) => { lp.frequency.setValueAtTime(820, w); lp.frequency.exponentialRampToValueAtTime(18000, w + 0.06); });
  // S1
  at(0, (w) => bell(w, 81, 0.045, 1.4)); at(.40, (w) => pluck(w, 74, 0.07)); at(.56, (w) => tick(w, 0.03, 4200));
  at(.88, (w) => { pluck(w, 77, 0.06); pluck(w + .02, 81, 0.04); }); at(1.0, (w) => tick(w, 0.03, 4800));
  at(1.1, (w) => whoosh(w, .22, 0.03, 1500, 5000));
  [1.48, 1.62, 1.74, 1.86, 1.98, 2.10, 2.22, 2.34].forEach((t, i) => at(t, (w) => { bell(w, [74, 76, 77, 81, 84, 86, 88, 89][i], 0.03, .7); tick(w, 0.012, 5000 + i * 300); }));
  at(2.44, (w) => pluck(w, 81, 0.04)); at(2.52, (w) => pluck(w, 77, 0.04));
  at(2.92, (w) => whoosh(w, .18, 0.035, 2500, 900)); at(3.0, (w) => whoosh(w, .2, 0.045, 600, 2600, 2));
  at(3.18, (w) => { sub(w, .3, 60, 40, .5); pluck(w, 62, 0.06); });
  // S2
  at(3.38, (w) => whoosh(w, .3, 0.035, 300, 900)); at(3.66, (w) => { sub(w, .42, 64, 36, .7); pluck(w, 57, 0.07); tick(w, 0.03, 2600); });
  at(3.96, (w) => sub(w, .14, 120, 80, .2)); at(4.10, (w) => sub(w, .14, 100, 70, .2));
  // S3
  at(4.40, (w) => rise(w, .88, 0.085)); at(5.20, (w) => whoosh(w, .35, 0.13, 4000, 300)); at(5.28, (w) => sub(w, .38, 55, 30, .9));
  at(5.32, (w) => whoosh(w, .22, 0.055, 3000, 500));
  // S4
  at(5.60, (w) => sub(w, .16, 50, 35, .6)); at(5.86, (w) => { sub(w, .2, 70, 45, .5); pluck(w, 50, 0.05); });
  at(6.60, (w) => whoosh(w, .5, 0.022, 800, 2500)); at(6.75, (w) => bell(w, 84, 0.035, 2.2));
  [[7.46, 81], [7.60, 77], [7.74, 74]].forEach(([t, m]) => at(t, (w) => pluck(w, m, 0.06, .25, .2)));
  at(7.88, (w) => tick(w, 0.03, 3000)); at(7.98, (w) => { bell(w, 86, 0.045, 1.2); glide(w, .45, 900, 1800, 0.022); whoosh(w, .45, 0.035, 1200, 6000); });
  at(8.34, (w) => tick(w, 0.035, 5200)); at(8.40, (w) => tick(w, 0.035, 5600));
  // S5–S6
  at(9.06, (w) => { tick(w, 0.045, 2400); whoosh(w - .02, .22, 0.028, 800, 2400); });
  at(9.26, (w) => whoosh(w, .22, 0.035, 1500, 600)); at(9.44, (w) => { whoosh(w, .12, 0.045, 5000, 1500); sub(w + .04, .22, 90, 60, .25); });
  for (let i = 0; i < 8; i++) at(9.50 + i * .0475, (w) => tick(w, 0.04, 2000 + ((i * 397) % 900)));
  // S7
  at(10.80, (w) => sub(w, .26, 60, 40, .5));
  [[11.22, 86], [11.32, 81], [11.40, 88]].forEach(([t, m]) => at(t, (w) => pluck(w, m, 0.045, .4)));
  at(12.0, (w) => whoosh(w, .75, 0.07, 300, 2000));
  for (let i = 0; i < 9; i++) at(12.30 + i * .065, (w) => tick(w, 0.022, 2600 + i * 260));
  at(12.90, (w) => bell(w, 86, 0.04, 1.0)); at(12.70, (w) => tick(w, 0.03, 3600)); at(12.80, (w) => pluck(w, 74, 0.065));
  at(12.96, (w) => pluck(w, 79, 0.04)); at(13.04, (w) => tick(w, 0.03, 4400));
  // S8
  at(13.76, (w) => whoosh(w, .44, 0.055, 500, 5000)); at(14.20, (w) => sub(w, .55, 70, 30, 1.0));
  at(14.28, (w) => whoosh(w, .8, 0.13, 4500, 250)); at(15.04, (w) => { whoosh(w, .1, 0.055, 6000, 1500); sub(w + .04, .28, 90, 50, .3); });
  at(15.42, (w) => pluck(w, 76, 0.06)); at(15.58, (w) => { whoosh(w - .02, .3, 0.045, 3500, 900); pluck(w + .02, 81, 0.06); });
  at(16.56, (w) => whoosh(w, .3, 0.035, 900, 3500));
  // S9
  at(16.80, (w) => bell(w, 81, 0.045, 1.2)); at(16.90, (w) => whoosh(w, .18, 0.028, 1200, 3000));
  [[17.08, 69], [17.13, 72], [17.20, 74], [17.25, 77]].forEach(([t, m]) => at(t, (w) => pluck(w, m, 0.045, .4)));
  at(17.98, (w) => glide(w, .3, 400, 1100, 0.028));
  // S11 (enters on the cut)
  atN(CUT, (w) => { sub(w, .45, 65, 30, .9); bell(w + .02, 86, 0.025, 2); bell(w + .08, 89, 0.02, 2); bell(w + .14, 93, 0.016, 2); });
  [20.05, 20.25, 20.40, 20.55, 20.70, 20.85, 20.95, 21.00, 21.15].forEach((t, i) => atN(TL(t), (w) => { whoosh(w, .32, 0.03, 600 + i * 140, 2600); tick(w + .36, 0.02, 3000 + i * 200); }));
  at(21.50, (w) => whoosh(w, .8, 0.05, 200, 900)); at(22.30, (w) => whoosh(w, 1.1, 0.035, 3000, 400));
  at(23.78, (w) => whoosh(w, .25, 0.035, 2000, 600)); at(23.90, (w) => rise(w, .8, 0.065));
  // S12
  at(24.0, (w) => { bell(w, 86, 0.04, 1.4); whoosh(w + .04, .36, 0.03, 1500, 6500); });
  at(24.38, (w) => tick(w, 0.035, 5200)); at(24.44, (w) => tick(w, 0.035, 5600));
  at(24.72, (w) => { sub(w, .45, 60, 30, 1.1); pluck(w, 62, 0.075); }); at(24.84, (w) => pluck(w, 69, 0.065));
  at(bt(32), (w) => { sub(w, .36, 55, 30, 1.4); bell(w, 74, 0.035, 3); bell(w + .03, 81, 0.03, 3); bell(w + .06, 86, 0.026, 3); });
  EV.sort((p, q) => p[0] - q[0]);
  if (offline) {                               // dev check: render the whole score at once (VGIntro.audioStats)
    master.gain.setValueAtTime(MASTER, 0);
    for (const [t, f] of EV) { try { f(0.05 + t); } catch (e) { console.warn("sound", t, e); } }
    return ac.startRendering();
  }

  let base = 0, timer = 0, i = 0;
  const sched = () => {
    const horizon = ac.currentTime - base + 0.3;
    while (i < EV.length && EV[i][0] <= horizon) {
      const [t, f] = EV[i++], when = base + t;
      if (when >= ac.currentTime - 0.03) { try { f(Math.max(when, ac.currentTime + 0.001)); } catch (e) { /* one sound failing never stops the show */ } }
    }
  };
  return {
    async start() {
      try { await Promise.race([ac.resume(), new Promise((r) => setTimeout(r, 400))]); } catch (e) {}
      if (ac.state !== "running") return false;
      base = ac.currentTime + 0.05;
      master.gain.setValueAtTime(0.0001, ac.currentTime); master.gain.exponentialRampToValueAtTime(MASTER, base + 0.04);
      sched(); timer = setInterval(sched, 40);
      return true;
    },
    running: () => ac.state === "running" && base > 0,
    t: () => ac.currentTime - base,
    stop(fade = 0.5) {
      clearInterval(timer);
      const n = ac.currentTime;
      try { master.gain.cancelScheduledValues(n); master.gain.setValueAtTime(Math.max(0.0001, master.gain.value), n); master.gain.exponentialRampToValueAtTime(0.0001, n + fade); } catch (e) {}
      setTimeout(() => { try { ac.close(); } catch (e) {} }, (fade + 0.3) * 1000);
    },
  };
}
const bt = (k) => DROP + k * BEAT;

/* dev: loudness of the score per half second (dBFS RMS / peak), no speakers needed */
async function audioStats() {
  const OAC = window.OfflineAudioContext || window.webkitOfflineAudioContext, sr = 44100;
  const buf = await Music(new OAC(2, sr * 30, sr));
  const L = buf.getChannelData(0), Rr = buf.getChannelData(1), win = sr / 2, rows = [];
  let peakAll = 0;
  for (let i = 0; i + win <= L.length; i += win) {
    let s = 0, p = 0;
    for (let j = i; j < i + win; j++) { const v = (L[j] + Rr[j]) / 2; s += v * v; p = Math.max(p, Math.abs(L[j]), Math.abs(Rr[j])); }
    peakAll = Math.max(peakAll, p);
    rows.push(`${(i / sr).toFixed(1)}:${(10 * Math.log10(s / win + 1e-12)).toFixed(0)}/${(20 * Math.log10(p + 1e-9)).toFixed(0)}`);
  }
  return { peak: (20 * Math.log10(peakAll)).toFixed(1), rows: rows.join(" ") };
}

/* ====================== the shipped intro: the film rendered to static/intro.mp4 (silent) ======================
   Dima, 2026-12-06: the live film is too heavy for weak Macs — everyone gets the video (one decoder, no WebGL / blur).
   Sound stays live and cheap: SUP/intro.m4a if this machine has it, else our synthesized score, started with the video. */
async function mountVideo(host, opt = {}) {
  css();
  const root = mk(host, "div", "vi");
  root.style.background = "#000";
  const v = mk(root, "video", "vi-full");
  v.muted = true; v.playsInline = true; v.preload = "auto";
  v.style.cssText = "width:100%;height:100%;object-fit:contain;background:#000";
  v.src = opt.src || "/static/intro.mp4";
  const skip = mk(root, "button", "vi-skip"); skip.type = "button"; skip.textContent = "Пропустить";
  let done = false, music = null, finish = null;
  const end = (skipped) => {
    if (done) return; done = true;
    window.removeEventListener("keydown", onKey, true);
    if (music) music.stop(skipped ? .45 : 2.2);
    try { v.pause(); } catch (e) { /* gone */ }
    if (finish) finish(skipped);
  };
  const onKey = (e) => { if (["Escape", "Enter", " "].includes(e.key)) { e.preventDefault(); end(true); } };
  await new Promise((ok) => { if (v.readyState >= 3) ok(); else { v.addEventListener("canplaythrough", ok, { once: true }); v.addEventListener("error", ok, { once: true }); setTimeout(ok, 4000); } });
  return {
    root, dur: DUR,
    play() {
      return new Promise(async (res) => {
        finish = res;
        if (v.error) { end(true); return; }
        root.addEventListener("click", () => end(true));
        window.addEventListener("keydown", onKey, true);
        if (opt.audio !== false) {
          music = await Track(opt.track === undefined ? "/api/setup/intro-audio" : opt.track);
          if (!music) music = Music();
        }
        v.addEventListener("ended", () => end(false), { once: true });
        try { await v.play(); } catch (e) { end(true); return; }
        if (music && !(await music.start())) music = null;
        setTimeout(() => skip.classList.add("on"), 1200);
      });
    },
    stop: () => end(true),
  };
}

window.VGIntro = { mount, mountVideo, DUR, audioStats };
})();
