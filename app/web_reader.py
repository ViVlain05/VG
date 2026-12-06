"""Окно браузера для чтения чатов с grok.com / chatgpt.com (app/chats_io.py). Отдельный процесс VG:

    VG --vg-web login <site>                  окно сайта, человек входит сам и закрывает окно
    VG --vg-web pull  <site> <known> <out>    скрытое окно читает чаты через внутренние адреса сайта -> out (JSON)

Куки — в своём постоянном профиле (SUP/web/profile), отдельно от основного окна VG. Пароли VG не видит и не хранит:
вход только руками человека в окне сайта. Запросы идут из самой страницы (fetch с её куками), наружу ничего не уходит.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

SITES = {"grok": "https://grok.com/", "chatgpt": "https://chatgpt.com/"}
TITLES = {"grok": "Войди в Grok и закрой окно", "chatgpt": "Войди в ChatGPT и закрой окно"}
UA_MAC = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
          "Version/18.5 Safari/605.1.15")

# Общая часть: состояние в window.__vg, Python забирает готовые чаты пачками (out.splice).
JS_HEAD = r"""
window.__vg = {state: 'run', n: 0, total: 0, out: [], err: ''};
const S = window.__vg, sleep = ms => new Promise(r => setTimeout(r, ms));
async function J(u, o, tries) {
  tries = tries || 0;
  const r = await fetch(u, Object.assign({credentials: 'include'}, o || {}));
  if (r.status === 429 && tries < 6) { await sleep(4000 * (tries + 1)); return J(u, o, tries + 1); }
  if (r.status === 401 || r.status === 403) throw new Error('login:' + r.status);
  if (!r.ok) throw new Error(u.split('?')[0] + ' ' + r.status);
  return r.json();
}
"""

JS_GROK = JS_HEAD + r"""
(async (known) => {
  try {
    const H = {'content-type': 'application/json'};
    const page = async (q) => { let all = [], tok = '';
      do { const d = await J('/rest/app-chat/conversations?pageSize=100' + q + (tok ? '&pageToken=' + encodeURIComponent(tok) : ''));
           all = all.concat(d.conversations || []); tok = d.nextPageToken || ''; } while (tok && all.length < 50000);
      return all; };
    const list = await page('');
    const byId = {}; for (const c of list) byId[c.conversationId] = c;
    try {                                   // проекты Grok; адрес неофициальный — не вышло, чаты всё равно читаем
      const w = await J('/rest/workspaces');
      const first = new Set(list.slice(0, 100).map(c => c.conversationId));
      for (const x of (w.workspaces || [])) {
        const id = x.workspaceId || x.id; if (!id) continue;
        const cs = await page('&workspaceId=' + encodeURIComponent(id));
        if (cs.length && cs.length >= Math.min(100, list.length) && cs.slice(0, 100).every(c => first.has(c.conversationId))) continue;  // фильтр не сработал
        for (const c of cs) { (byId[c.conversationId] = byId[c.conversationId] || c).__project = x.name || x.title || 'Проект'; }
      }
    } catch (e) { if (String(e.message).startsWith('login:')) throw e; }
    const all = Object.values(byId); S.total = all.length;
    for (const c of all) {
      const id = c.conversationId, mt = String(c.modifyTime || '');
      if (known[id] && known[id] === mt) { S.out.push({id, same: true}); S.n++; continue; }
      const nodes = await J(`/rest/app-chat/conversations/${id}/response-node?includeThreads=true`);
      const ids = (nodes.responseNodes || []).map(n => n.responseId);
      let resp = [];
      for (let i = 0; i < ids.length; i += 100) {
        const d = await J(`/rest/app-chat/conversations/${id}/load-responses`, {method: 'POST', headers: H, body: JSON.stringify({responseIds: ids.slice(i, i + 100)})});
        resp = resp.concat(d.responses || []);
      }
      S.out.push({id, title: c.title || '', createTime: c.createTime, modifyTime: c.modifyTime, mtime: mt,
                  project: c.__project || null, nodes: nodes.responseNodes || [], responses: resp});
      S.n++; await sleep(150);
    }
    S.state = 'done';
  } catch (e) { S.err = String(e.message || e); S.state = S.err.startsWith('login:') ? 'login' : 'error'; }
})(__KNOWN__); 1;
"""

JS_GPT = JS_HEAD + r"""
(async (known) => {
  try {
    const sess = await J('/api/auth/session');
    if (!sess || !sess.accessToken) throw new Error('login:no-session');
    const H = {Authorization: 'Bearer ' + sess.accessToken};
    const byId = {};
    for (let off = 0; off < 100000; off += 100) {
      const d = await J(`/backend-api/conversations?offset=${off}&limit=100&order=updated`, {headers: H});
      const it = d.items || []; for (const c of it) byId[c.id] = c;
      if (it.length < 100 || (d.total && off + 100 >= d.total)) break;
    }
    try {                                   // проекты ChatGPT (их чатов нет в общем списке); адрес неофициальный
      let cur = '';
      for (let k = 0; k < 50; k++) {
        const sb = await J('/backend-api/gizmos/snorlax/sidebar?conversations_per_gizmo=0' + (cur ? '&cursor=' + encodeURIComponent(cur) : ''), {headers: H});
        for (const it of (sb.items || [])) {
          const g = (it.gizmo && (it.gizmo.gizmo || it.gizmo)) || {}; const gid = g.id; if (!gid) continue;
          const name = (g.display && g.display.name) || g.name || 'Проект';
          let c2 = '0';
          for (let j = 0; j < 100 && c2 !== null && c2 !== undefined; j++) {
            const d = await J(`/backend-api/gizmos/${gid}/conversations?cursor=${encodeURIComponent(c2)}`, {headers: H});
            for (const c of (d.items || [])) { (byId[c.id] = byId[c.id] || c).__project = name; }
            c2 = d.cursor; if (!(d.items || []).length) break;
          }
        }
        cur = sb.cursor; if (!cur) break;
      }
    } catch (e) { if (String(e.message).startsWith('login:')) throw e; }
    const all = Object.values(byId); S.total = all.length;
    for (const c of all) {
      const id = c.id, mt = String(c.update_time || '');
      if (known[id] && known[id] === mt) { S.out.push({id, same: true}); S.n++; continue; }
      const d = await J(`/backend-api/conversation/${id}`, {headers: H});
      S.out.push({id, mtime: mt, project: c.__project || null, data: d});
      S.n++; await sleep(350);
    }
    S.state = 'done';
  } catch (e) { S.err = String(e.message || e); S.state = S.err.startsWith('login:') ? 'login' : 'error'; }
})(__KNOWN__); 1;
"""


def _profile() -> Path:
    from app.common import SUP
    p = SUP / "web" / "profile"
    p.mkdir(parents=True, exist_ok=True)
    return p


# Вход есть? Ставит window.__vgAuth = 'yes' / 'no' (страница входа другого домена — 'no').
JS_AUTH = {
    "grok": r"""window.__vgAuth = 'wait'; (async () => { try {
      if (location.host !== 'grok.com') { window.__vgAuth = 'no'; return; }
      const r = await fetch('/rest/app-chat/conversations?pageSize=1', {credentials: 'include'});
      window.__vgAuth = r.ok ? 'yes' : 'no'; } catch (e) { window.__vgAuth = 'no'; } })(); 1;""",
    "chatgpt": r"""window.__vgAuth = 'wait'; (async () => { try {
      if (location.host !== 'chatgpt.com') { window.__vgAuth = 'no'; return; }
      const s = await (await fetch('/api/auth/session', {credentials: 'include'})).json();
      window.__vgAuth = s && s.accessToken ? 'yes' : 'no'; } catch (e) { window.__vgAuth = 'no'; } })(); 1;""",
}
# Mac: своё постоянное хранилище WebKit. Главное окно VG (private_mode) при каждом запуске СТИРАЕТ
# defaultDataStore этого же процесса-питона — вход в Grok/ChatGPT пропадал после перезапуска VG (Дима, 2026-12-07).
STORE_UUID = "6D5C3F7A-2B1E-4C8D-9A0F-56E1B7C4D2A9"


def _own_store() -> None:
    if sys.platform != "darwin":
        return
    try:
        import WebKit
        from Foundation import NSUUID
        from webview.platforms import cocoa
        real = WebKit.WKWebsiteDataStore
        if not hasattr(real, "dataStoreForIdentifier_"):       # macOS < 14: остаётся общее хранилище
            return
        store = real.dataStoreForIdentifier_(NSUUID.alloc().initWithUUIDString_(STORE_UUID))

        class _DS:
            @staticmethod
            def defaultDataStore():
                return store

            def __getattr__(self, k):
                return getattr(real, k)

        class _Init:
            @staticmethod
            def init():
                c = WebKit.WKWebViewConfiguration.alloc().init()
                c.setWebsiteDataStore_(store)      # pywebview ставит хранилище уже ПОСЛЕ создания WKWebView — поздно
                return c

        class _Cfg:
            @staticmethod
            def alloc():
                return _Init()

            def __getattr__(self, k):
                return getattr(WebKit.WKWebViewConfiguration, k)

        class _WK:
            WKWebsiteDataStore = _DS()
            WKWebViewConfiguration = _Cfg()

            def __getattr__(self, k):
                return getattr(WebKit, k)
        cocoa.WebKit = _WK()
    except Exception as e:  # noqa: BLE001
        print("web store:", e, file=sys.stderr)


def _accessory() -> None:
    """Mac: скрытое окно чтения без значка в Dock."""
    if sys.platform != "darwin":
        return
    try:
        from AppKit import NSApplication
        NSApplication.sharedApplication().setActivationPolicy_(1)
    except Exception:  # noqa: BLE001
        pass


def _start(window, func=None) -> None:
    import webview
    _own_store()
    kw = {"private_mode": False, "storage_path": str(_profile())}
    if sys.platform == "darwin":
        kw["user_agent"] = UA_MAC
    webview.start(func, window if func else None, **kw)


def _js(window, code: str):
    try:
        return window.run_js(code)
    except Exception:  # noqa: BLE001 — страница как раз переходит на другой адрес
        return None


def _authed(window, site: str) -> bool:
    _js(window, JS_AUTH[site])
    for _ in range(40):
        time.sleep(0.25)
        v = _js(window, "window.__vgAuth || ''")
        if v in ("yes", "no"):
            return v == "yes"
    return False


def _read(window, site: str, known: dict, res: dict) -> None:
    """Чтение всех чатов в уже открытой странице сайта -> res (state, err, chats)."""
    js = (JS_GROK if site == "grok" else JS_GPT).replace("__KNOWN__", json.dumps(known))
    window.run_js(js)
    t0, last = time.time(), time.time()
    while time.time() - t0 < 3 * 3600:
        time.sleep(1.0)
        st = json.loads(_js(window, "JSON.stringify({s: __vg.state, e: __vg.err})") or "{}")
        while True:
            part = json.loads(_js(window, "JSON.stringify(__vg.out.splice(0, 25))") or "[]")
            if not part:
                break
            res["chats"].extend(part)
            last = time.time()
        if st.get("s") and st.get("s") != "run":
            res["state"], res["err"] = st["s"], st.get("e") or ""
            return
        if time.time() - last > 900:
            res["state"], res["err"] = "error", "сайт перестал отвечать"
            return


def _run(site: str, known_path: str, out_path: str, visible: bool) -> int:
    """visible (вход): окно сайта; как только вход есть — окно прячется и чаты читаются тут же, в этом процессе.
    Закрыл окно, не войдя, — state login. Скрытое (обновление): сразу читать с сохранённым входом."""
    import webview
    known = {}
    try:
        known = json.loads(Path(known_path).read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        pass
    res: dict = {"state": "login" if visible else "error", "err": "вход не выполнен" if visible else "не дождался страницы",
                 "chats": []}
    out = Path(out_path)
    done = threading.Event()

    def write() -> None:
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
        tmp.replace(out)

    def work(window) -> None:
        try:
            if not window.events.loaded.wait(90):
                return
            time.sleep(3)                         # сайт дорисовывается / проходит проверку браузера
            if visible:
                while not done.is_set() and not _authed(window, site):
                    time.sleep(2)
                if done.is_set():
                    return
                window.set_title("Вход есть — VG читает чаты")
                time.sleep(1.5)
                window.hide()
            _read(window, site, known, res)
        except Exception as e:  # noqa: BLE001
            if not done.is_set():
                res["state"], res["err"] = "error", str(e)[:300]
        finally:
            write()
            time.sleep(1.5)                       # WebKit дописывает куки на диск
            try:
                window.destroy()
            except Exception:  # noqa: BLE001
                pass

    if not visible:
        _accessory()
    w = webview.create_window(TITLES[site] if visible else "VG · чтение чатов", SITES[site], hidden=not visible,
                              width=1100 if visible else 900, height=820 if visible else 700)
    w.events.closed += lambda: done.set()
    _start(w, work)
    done.set()
    if not out.exists() or (visible and res["state"] == "login"):
        write()
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 4 and argv[0] in ("login", "pull") and argv[1] in SITES:
        return _run(argv[1], argv[2], argv[3], argv[0] == "login")
    print("usage: --vg-web login|pull <grok|chatgpt> <known> <out>", file=sys.stderr)
    return 2

