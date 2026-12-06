"""Safety rules for the Qwen Chat agent. Pure decisions: ok / ask / deny.

* deny  — HARD guardrails, always on (even in «Всё без вопросов»): never touch the live setup (Claude, Premiere/AE/AME, Parallels/VM,
          VG/Cline servers and app signatures), no sudo / disk formatting / shutdown, no `rm` (deletes go to the Trash), heavy jobs during a render.
* ask   — dangerous but legitimate: asked in «Спрашивать перед опасным» mode, silent in «Всё без вопросов».
* ok    — reads, searches, writes inside the chosen folder.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

TEMP_ROOTS = ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders", "/dev/null", "/dev/stdout", "/dev/stderr")
SYSTEM_ROOTS = ("/System", "/Library", "/Applications", "/usr", "/bin", "/sbin", "/etc", "/private/etc", "/var", "/private/var", "/opt", "/Volumes", "/cores")


def home() -> Path:
    return Path(os.path.expanduser("~"))


def protected_apps() -> list[Path]:
    h = home()
    out = []
    for base in (Path("/Applications"), h / "Applications"):
        for n in ("VG.app", "Cline.app", "Cline Qwen.app", "Qwen Chat.app", "GigaAM.app"):
            out.append(base / n)
    return out


def protected_trees() -> list[tuple[Path, str]]:
    h = home()
    return [(h / "VG", "исходники VG (~/VG)"), (h / ".vg_stage", "резервные копии и стейджинг VG (~/.vg_stage)"),
            (h / "Library/Application Support/VG", "данные VG (Application Support/VG)"),
            (h / "Library/Application Support/QwenChat", "данные самого Qwen Chat")]


@dataclass
class Verdict:
    kind: str = "ok"                   # ok | ask | deny
    reason: str = ""
    title: str = ""
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.kind == "ok"


OK = Verdict()


@dataclass
class Ctx:
    mode: str = "mac"                  # mac | folder
    root: Path | None = None           # workspace folder (folder mode)
    perm: str = "ask"                  # ask | free
    render_busy: object = None         # callable -> None | {"app": ...}
    proc_match: object = None          # callable(pattern, full:bool) -> list[str] command lines of matching processes
    pid_cmd: object = None             # callable(pid:int) -> str

    def cwd(self) -> Path:
        return self.root if (self.mode == "folder" and self.root) else home()


def norm(p: str | Path, cwd: Path | None = None) -> Path:
    s = os.path.expanduser(str(p))
    if not os.path.isabs(s):
        s = os.path.join(str(cwd or home()), s)
    return Path(os.path.normpath(s))


def real(p: Path) -> Path:
    try:
        return Path(os.path.realpath(p))
    except OSError:
        return p


def under(p: Path, root: Path | str) -> bool:
    try:
        Path(p).relative_to(Path(root))
        return True
    except ValueError:
        return False


def in_temp(p: Path) -> bool:
    return any(under(p, t) or str(p) == t for t in TEMP_ROOTS) or under(p, os.environ.get("TMPDIR", "/nonexistent-tmp"))


def scratch(p: Path) -> bool:
    """A temp location that is not inside the user's home (on a real Mac $HOME is never under /tmp or /var/folders)."""
    return in_temp(p) and not under(p, home())


def in_system(p: Path) -> bool:
    if in_temp(p):
        return False
    return any(under(p, s) for s in SYSTEM_ROOTS)


def _both(p: Path) -> list[Path]:
    r = real(p)
    return [p] if r == p else [p, r]


# --------------------------------------------------------------------------------------------------------- paths
def check_write_path(ctx: Ctx, path: Path, what: str = "запись") -> Verdict:
    """what: 'запись' | 'удаление' | 'перемещение'. Returns the most severe verdict."""
    out = OK
    for p in _both(path):
        for app in protected_apps():
            if under(p, app) or p == app:
                return Verdict("deny", f"{app.name} защищено: нельзя менять приложение (подпись и разрешения macOS сломаются)")
        for tree, label in protected_trees():
            if under(p, tree) or p == tree:
                if ctx.root and (under(real(ctx.root), tree) or real(ctx.root) == tree or under(ctx.root, tree)):
                    continue
                return Verdict("deny", f"{label} защищены от изменений — выбери эту папку рабочей, если нужно её править")
    p = path
    if scratch(p):
        return OK
    if in_system(p):
        out = Verdict("ask", f"{what} в системной папке", f"Системная папка", str(path))
    elif ctx.mode == "folder" and ctx.root:
        if not (under(p, ctx.root) or p == ctx.root or under(real(p), real(ctx.root))):
            out = Verdict("ask", f"{what} вне рабочей папки", "Вне рабочей папки", str(path))
    elif ctx.mode == "mac":
        h = home()
        sens = [h / ".ssh", h / ".gnupg", h / "Library/Keychains", h / "Library/LaunchAgents", h / "Library/LaunchDaemons",
                h / ".zshrc", h / ".zprofile", h / ".zshenv", h / ".bash_profile", h / ".bashrc", h / ".profile", h / ".gitconfig",
                h / "Library/Preferences", h / "Library/Application Support/com.apple.TCC"]
        if not under(p, h):
            out = Verdict("ask", f"{what} вне домашней папки", "Вне домашней папки", str(path))
        elif any(under(p, s) or p == s for s in sens):
            out = Verdict("ask", f"{what} в чувствительном месте", "Чувствительное место", str(path))
    if what == "удаление" and out.kind == "ok":
        out = Verdict("ask", "удаление (в Корзину)", "Удаление", str(path))
    return out


def check_read_path(ctx: Ctx, path: Path) -> Verdict:
    h = home()
    for p in _both(path):
        for s in (h / ".ssh", h / ".gnupg", h / "Library/Keychains"):
            if under(p, s) or p == s:
                if p.name.endswith(".pub") or p.name in ("known_hosts", "config"):
                    continue
                return Verdict("ask", "чтение секретных ключей/связки ключей", "Секреты", str(path))
    return OK


# --------------------------------------------------------------------------------------------------------- shell
_SEP = re.compile(r"\s*(?:;|&&|\|\||\||\n)\s*")
_B = r"(?:^|[\s;&|(`{])"
RM_RE = re.compile(_B + r"(?:rm|rmdir|unlink|srm|shred)(?=\s|$)")
FIND_DEL_RE = re.compile(r"\bfind\b.*(?:-delete\b|-exec\s+(?:/bin/)?rm\b)|xargs\s+(?:-\S+\s+)*(?:/bin/)?rm\b")
PYRM_RE = re.compile(r"shutil\.rmtree|os\.(?:remove|unlink|rmdir)\(|\.unlink\(|rmtree\(|send2trash")
SUDO_RE = re.compile(_B + r"(?:sudo|doas|pkexec)(?=\s|$)|\bsu\s+-")
FORMAT_RE = re.compile(r"\bdiskutil\s+(?:\S+\s+)*(?:erase\w*|partitionDisk|reformat|zeroDisk|randomDisk|secureErase|eraseVolume|eraseDisk|"
                       r"apfs\s+(?:delete\w*|erase\w*)|coreStorage\s+delete)|\b(?:newfs\w*|mkfs\S*|fdisk|gpt)\b|\bdd\b[^\n]*\bof=/dev/|"
                       r">\s*/dev/r?disk|\bcsrutil\b|\basr\s+restore|\bhdiutil\s+(?:\S+\s+)*erase", re.I)
POWER_RE = re.compile(_B + r"(?:shutdown|reboot|halt|poweroff)(?=\s|$)|\bpmset\s+(?:sleepnow|displaysleepnow)|\bnvram\s+-[cd]")
KILL_RE = re.compile(_B + r"(?:kill|pkill|killall)(?=\s|$)")
LAUNCHCTL_RE = re.compile(_B + r"launchctl\s+(?:bootout|unload|remove|kill|stop|disable|kickstart\s+-k)\b")
HEAVY_RE = re.compile(_B + r"(?:ffmpeg|HandBrakeCLI|xcodebuild|docker|blender|magick\s+.*\.(?:mov|mp4)|swift\s+build|cargo\s+build|"
                      r"brew\s+(?:install|upgrade|reinstall)|pip3?\s+install|npm\s+(?:install|ci)|yarn\s+install|pnpm\s+install|"
                      r"make\s+-j|cmake\s+--build|7z\s+a|zip\s+-r|tar\s+-?c)\b|\bpython\S*\s+.*\b(?:torch|transformers|diffusers|whisper|demucs)\b")
MODEL_RE = re.compile(_B + r"(?:ollama\s+(?:run|serve|pull)|llama[-_]?(?:cli|server|cpp)|mlx_lm\S*|mlx_vlm\S*|mlx_whisper|whisper(?:-cli|\.cpp)?|vllm|lms)\b|"
                      r"-m\s+mlx_(?:lm|vlm|whisper)\b|-m\s+whisper\b")
PROC_PROTECT_RE = re.compile(r"claude|premiere|after\s*effects|afterfx|media\s*encoder|parallels|\bprl[_-]|prlctl|prl_|cline|mlx_lm|"
                             r"qwen[ _]?chat|qwen_chat|gm_worker|\bvg\b|/vg/|vg\.app|ru\.hivi\.vg|vg_stage|vg_serve|vg-server", re.I)
SERVER_RE = re.compile(r"(?:python\S*|\.venv\S*/bin/\S+|\bnohup)\s+(?:-\S+\s+)*\S*(?:cline_model|cline_app|cline_serve|qwen_chat|gm_worker|vg_server)\S*", re.I)
MUTATE_RE = re.compile(_B + r"(?:rm|mv|cp|ditto|rsync|codesign|xattr|chmod|chown|chflags|touch|tee|truncate|ln|install|dd|mkdir|rmdir|unzip|tar|"
                       r"sed\s+-[a-zA-Z]*i|perl\s+-[a-zA-Z]*i|git\s+(?:checkout|reset|clean|apply|restore|commit|merge|pull|rebase|stash|mv|rm)|"
                       r"defaults\s+(?:write|delete)|plutil\s+-(?:replace|insert|remove)|PlistBuddy|osascript|trash|pip3?|npm|brew|launchctl|spctl|python\S*\s+-c)(?=\s|$)")
UPLOAD_RE = re.compile(r"\bcurl\b[^\n]*?(?:\s-X\s*(?:POST|PUT|PATCH|DELETE)|\s-d\s|\s-d\S|--data|\s-F\s|\s-F\S|--form|\s-T\s|--upload-file|--json)|"
                       r"\bwget\b[^\n]*--(?:post|method)|" + _B + r"(?:scp|sftp|ftp|nc|ncat|netcat|ssh|telnet|sendmail|msmtp|mail|mutt)(?=\s|$)|"
                       r"\brsync\b[^\n]*\S+@\S+:|\baws\s+s3\s+(?:cp|sync|rm|mv)|\bgh\s+(?:pr|issue|release|repo|gist)\s+(?:create|edit|merge|close|delete|comment)|\bgit\s+push\b")
SYSADMIN_RE = re.compile(_B + r"(?:systemsetup|networksetup|pmset|scutil|spctl|tmutil|mdutil|dscl|sysadminctl|pfctl|diskutil|crontab|at|"
                         r"defaults\s+(?:write|delete)|launchctl|chsh|dseditgroup|profiles|softwareupdate|kextload|kextunload)(?=\s|$)")
PKG_RE = re.compile(_B + r"(?:brew|pip3?|pipx|npm|npx|yarn|pnpm|gem|cargo|mas|conda|uv)\s+(?:\S+\s+)*(?:install|uninstall|remove|upgrade|update|reinstall|cask|tap|untap)\b")
GITBAD_RE = re.compile(r"\bgit\s+(?:reset\s+--hard|clean\b|checkout\s+--|branch\s+-D|rebase\b|restore\b|stash\s+(?:drop|clear)|push\b|filter-branch|reflog\s+expire)")
CHMODR_RE = re.compile(_B + r"(?:chmod|chown|chgrp)\s+(?:-\S*R\S*|--recursive)")
PATH_TOKEN_RE = re.compile(r"(?:(?<=[\s='\"(:])|^)(~(?:/[^\s'\";|&<>()]*)?|/[^\s'\";|&<>()]*)")
NOISE_RE = re.compile(r"\d?>>?\s*/dev/(?:null|stdout|stderr)|\d>&\d|&>\s*/dev/null|>&\s*\d")


def _tokens_after(cmd: str, name: str) -> list[str]:
    out = []
    for seg in _SEP.split(cmd):
        try:
            t = shlex.split(seg)
        except ValueError:
            t = seg.split()
        for i, w in enumerate(t):
            if os.path.basename(w) == name:
                out.append(t[i + 1:])
                break
    return out


def _paths_in(cmd: str, cwd: Path) -> list[Path]:
    clean = NOISE_RE.sub(" ", cmd)
    out = []
    for m in PATH_TOKEN_RE.finditer(clean):
        s = m.group(1).rstrip(",.)")
        if len(s) > 1 or s == "~":
            out.append(norm(s, cwd))
    return out


def _mentions_tree(cmd: str, tree: Path) -> bool:
    c = cmd.replace("\\ ", " ")
    rel = tree.relative_to(home()) if under(tree, home()) else None
    alts = [str(tree)] + ([f"~/{rel}", f"$HOME/{rel}", f"${{HOME}}/{rel}"] if rel else [])
    return any(re.search(re.escape(a) + r"(?![\w.\-])", c) for a in alts)


def _protected_app_regex() -> re.Pattern:
    names = [re.escape(n.name) for n in protected_apps()]
    return re.compile("|".join(sorted(set(names), key=len, reverse=True)))


def _proc_lines(ctx: Ctx, pattern: str, full: bool) -> list[str]:
    f = ctx.proc_match or default_proc_match
    try:
        return list(f(pattern, full))
    except Exception:  # noqa: BLE001
        return []


def default_proc_match(pattern: str, full: bool) -> list[str]:
    r = subprocess.run(["pgrep", "-fl" if full else "-l", pattern] if full else ["pgrep", "-l", "-i", pattern], capture_output=True, text=True, timeout=5)
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


def default_pid_cmd(pid: int) -> str:
    r = subprocess.run(["ps", "-p", str(pid), "-o", "args="], capture_output=True, text=True, timeout=5)
    return r.stdout.strip()


def _check_kill(ctx: Ctx, cmd: str) -> Verdict:
    """kill / pkill / killall / launchctl — protected processes are never touched, everything else is 'ask'."""
    if re.search(r"\$\(|`", cmd) and KILL_RE.search(cmd):
        return Verdict("deny", "kill с подстановкой команд не поддерживается — укажи PID или имя процесса явно")
    for name in ("kill", "pkill", "killall"):
        for args in _tokens_after(cmd, name):
            targets = [a for a in args if not a.startswith("-")]
            if name == "kill":
                for a in targets:
                    if not a.lstrip("-").isdigit():
                        continue
                    pid = int(a)
                    if pid <= 1 or a.startswith("-") or pid == os.getpid():
                        return Verdict("deny", "kill для PID ≤ 1 / группы процессов / самого Qwen Chat запрещён")
                    line = (ctx.pid_cmd or default_pid_cmd)(pid) if True else ""
                    if line and PROC_PROTECT_RE.search(line):
                        return Verdict("deny", f"процесс защищён (Claude / Premiere / Parallels / VG / Cline / Qwen Chat): {line[:80]}")
            else:
                if not targets or any(t in (".", "*", ".*", "-1", "0") for t in targets) or any(a in ("-u", "-U") for a in args):
                    return Verdict("deny", "массовое завершение процессов запрещено — укажи конкретное имя")
                for t in targets:
                    if PROC_PROTECT_RE.search(t):
                        return Verdict("deny", f"процесс «{t}» защищён (Claude / Premiere / Parallels / VG / Cline / Qwen Chat)")
                    for line in _proc_lines(ctx, t, name == "pkill" and "-f" in args):
                        if PROC_PROTECT_RE.search(line):
                            return Verdict("deny", f"под шаблон «{t}» попадает защищённый процесс: {line[:80]}")
    if LAUNCHCTL_RE.search(cmd):
        if PROC_PROTECT_RE.search(cmd):
            return Verdict("deny", "launchctl для защищённого сервиса запрещён")
    return Verdict("ask", "завершение процессов / служб", "Завершение процессов", cmd[:300])


def check_shell(ctx: Ctx, cmd: str, cwd: Path | None = None) -> Verdict:
    cwd = cwd or ctx.cwd()
    c = cmd.strip()
    if not c:
        return Verdict("deny", "пустая команда")
    if SUDO_RE.search(c):
        return Verdict("deny", "sudo не поддерживается (нет терминала для пароля) — если нужно, выполни это сам в Терминале")
    if FORMAT_RE.search(c):
        return Verdict("deny", "форматирование/стирание дисков и csrutil запрещены всегда")
    if POWER_RE.search(c):
        return Verdict("deny", "выключение/перезагрузка Mac запрещены: идут рендеры и виртуалка")
    # deletes always go to the Trash
    if RM_RE.search(c) or FIND_DEL_RE.search(c) or PYRM_RE.search(c):
        targets = [p for seg in _tokens_after(c, "rm") for p in seg if not p.startswith("-")]
        simple = bool(targets) and not FIND_DEL_RE.search(c) and not PYRM_RE.search(c) and len(_tokens_after(c, "rm")) == 1 and \
            all(scratch(norm(t, cwd)) for t in targets) and \
            not re.search(_B + r"(?:rmdir|unlink|srm|shred)(?=\s|$)", c) and not re.search(r"[;&|]", c)
        if not simple:
            return Verdict("deny", "rm / удаление командой запрещено: используй инструмент trash — он кладёт файлы в Корзину, их можно вернуть")
    app_re = _protected_app_regex()
    probe = NOISE_RE.sub(" ", c)
    if not re.search(r"(?:\s-s\b|--sign|--force|\s-f\b|--remove-signature|\s-r\b)", probe):
        probe = re.sub(_B + r"codesign\b", " ", probe)          # codesign -d / -v / --verify only reads
    if not re.search(r"\s-[a-zA-Z]*[cdwr]\b", probe):
        probe = re.sub(_B + r"xattr\b", " ", probe)             # xattr -l / -p only reads
    probe = re.sub(_B + r"launchctl\s+(?:list|print|print-disabled|blame|managerpid|version)\b", " ", probe)
    mutating = bool(MUTATE_RE.search(probe) or re.search(r"(?<![\d&>])>(?!&)", probe))
    if app_re.search(c) and mutating:
        m = app_re.search(c).group(0)
        return Verdict("deny", f"{m} защищено: подпись и разрешения приложения не трогаем")
    if SERVER_RE.search(c):
        return Verdict("deny", "серверы VG / Cline / Qwen Chat запускать и останавливать отсюда нельзя")
    pr = re.search(_B + r"prlctl\s+(\S+)", c)
    if pr and pr.group(1) not in ("list", "status", "--version", "-v", "--help", "info"):
        return Verdict("deny", "виртуальную машину Parallels не трогаем: разрешены только prlctl list/status")
    if re.search(_B + r"(?:prl_|prlsrvctl|prl-)\S*", c) and mutating:
        return Verdict("deny", "Parallels не трогаем")
    if KILL_RE.search(c) or LAUNCHCTL_RE.search(c):
        v = _check_kill(ctx, c)
        if v.kind == "deny":
            return v
        kill_v = v
    else:
        kill_v = OK
    if MODEL_RE.search(c):
        return Verdict("deny", "запускать вторую модель нельзя: Qwen 27B уже занимает память (одна тяжёлая модель за раз)")
    if HEAVY_RE.search(c):
        rb = ctx.render_busy() if callable(ctx.render_busy) else None
        if rb:
            return Verdict("deny", f"идёт рендер ({rb.get('app', 'видео')}) — тяжёлые команды сейчас запрещены, чтобы не тормозить его. Повтори после рендера")
    # protected trees (writes only; reads are fine)
    if mutating:
        for tree, label in protected_trees():
            if ctx.root and (under(real(ctx.root), tree) or real(ctx.root) == tree):
                continue
            hit = _mentions_tree(c, tree) or any(under(p, tree) or p == tree for p in _paths_in(c, cwd)) or under(cwd, tree) or cwd == tree
            if hit:
                return Verdict("deny", f"{label} защищены от изменений — выбери эту папку рабочей, если нужно её править")
    # --- dangerous (ask)
    asks: list[tuple[str, str]] = []
    if kill_v.kind == "ask":
        asks.append((kill_v.reason, kill_v.title))
    if UPLOAD_RE.search(c):
        asks.append(("отправка данных в сеть / публикация", "Отправка в сеть"))
    if GITBAD_RE.search(c):
        asks.append(("опасная git-операция (потеря изменений или публикация)", "Git"))
    if CHMODR_RE.search(c):
        asks.append(("рекурсивная смена прав", "Права доступа"))
    if SYSADMIN_RE.search(c):
        asks.append(("системная настройка macOS", "Системная настройка"))
    if PKG_RE.search(c):
        asks.append(("установка / удаление программ", "Установка программ"))
    if "osascript" in c:
        v = check_osascript(ctx, c)
        if v.kind == "deny":
            return v
        if v.kind == "ask":
            asks.append((v.reason, v.title))
    if mutating:
        paths = _paths_in(c, cwd)
        sysp = [p for p in paths if in_system(p) and not under(p, home())]
        if sysp:
            asks.append(("изменение системных папок", "Системная папка"))
        elif ctx.mode == "folder" and ctx.root:
            outside = [p for p in paths if not scratch(p) and not (under(p, ctx.root) or p == ctx.root) and str(p) != "/"]
            outside = [p for p in outside if not str(p).startswith("/dev/")]
            if outside:
                asks.append(("запись вне рабочей папки", "Вне рабочей папки"))
    if asks:
        return Verdict("ask", "; ".join(dict.fromkeys(a[0] for a in asks)), asks[0][1], c[:600])
    return OK


# --------------------------------------------------------------------------------------------------------- AppleScript
def check_osascript(ctx: Ctx, script: str) -> Verdict:
    s = script
    low = s.lower()
    names = r"claude|premiere|after effects|media encoder|parallels|cline|qwen chat"
    if re.search(rf"(?:{names})", low) and re.search(r"\b(?:quit|close|shut down|kill|suspend|stop|pause|delete|restart|force quit)\b", low):
        return Verdict("deny", "управлять закрытием Claude / Premiere / After Effects / Media Encoder / Parallels / Cline / Qwen Chat нельзя")
    if re.search(r"\b(?:shut down|restart|log out|sleep)\b", low) and "application \"system events\"" in low.replace("'", '"'):
        return Verdict("deny", "выключение / перезагрузка / выход из системы запрещены")
    if re.search(r"do shell script\s+\"?sudo|with administrator privileges", low):
        return Verdict("deny", "права администратора через AppleScript запрещены")
    if "do shell script" in low:
        inner = re.findall(r'do shell script\s+("(?:[^"\\]|\\.)*")', s)
        for q in inner:
            v = check_shell(ctx, q[1:-1].replace('\\"', '"'))
            if v.kind == "deny":
                return v
    asks = []
    if re.search(r"\b(?:delete|move to trash|empty trash|erase)\b", low):
        asks.append("удаление через AppleScript")
    if re.search(r"\b(?:send|outgoing message|make new outgoing)\b", low):
        asks.append("отправка сообщения / письма")
    if re.search(r"\bquit\b", low):
        asks.append("закрытие приложения")
    if re.search(r"\b(?:keystroke|key code|click|key down)\b", low):
        asks.append("управление клавиатурой / мышью (Универсальный доступ)")
    if "do shell script" in low:
        asks.append("запуск shell из AppleScript")
    if asks:
        return Verdict("ask", "; ".join(asks), "AppleScript", s[:600])
    return OK


# --------------------------------------------------------------------------------------------------------- macOS permissions
TCC_FS = re.compile(r"Operation not permitted|PermissionError|Errno 1\]|not permitted|Permission denied.*Library|authorization denied", re.I)
TCC_AUTO = re.compile(r"-1743|not authori[sz]ed to send Apple events|Not authorized to send Apple events", re.I)
TCC_ACC = re.compile(r"-25211|-1719|assistive access|not allowed assistive|не разрешён вспомогательный", re.I)


def tcc_hint(text: str) -> str:
    t = text or ""
    if TCC_AUTO.search(t):
        return ("macOS не дал управлять этим приложением. Открой Системные настройки → Конфиденциальность и безопасность → Автоматизация → "
                "«Qwen Chat» и включи нужное приложение (обычно всплывает окно с вопросом — нажми «Разрешить»).")
    if TCC_ACC.search(t):
        return ("Для управления кнопками и клавишами нужен Универсальный доступ: Системные настройки → Конфиденциальность и безопасность → "
                "Универсальный доступ → включи «Qwen Chat».")
    if TCC_FS.search(t):
        return ("macOS закрыла доступ к этому месту. Включи «Qwen Chat» в Системные настройки → Конфиденциальность и безопасность → "
                "Полный доступ к диску (или Файлы и папки) и перезапусти приложение. Если это системный раздел — его защищает SIP, обойти нельзя.")
    return ""


# --------------------------------------------------------------------------------------------------------- tool dispatch
def check_tool(ctx: Ctx, name: str, args: dict) -> Verdict:
    """Verdict for one tool call (before the permission mode is applied)."""
    cwd = ctx.cwd()
    try:
        if name in ("read_file", "list_dir"):
            return check_read_path(ctx, norm(args.get("path") or ".", cwd))
        if name == "search_files":
            return check_read_path(ctx, norm(args.get("path") or ".", cwd)) if args.get("path") else OK
        if name in ("write_file", "edit_file"):
            return check_write_path(ctx, norm(args.get("path") or "", cwd))
        if name == "move_file":
            a = check_write_path(ctx, norm(args.get("source") or "", cwd), "перемещение")
            b = check_write_path(ctx, norm(args.get("destination") or "", cwd), "запись")
            return a if (a.kind == "deny" or (a.kind == "ask" and b.kind != "deny")) else b
        if name == "trash":
            return check_write_path(ctx, norm(args.get("path") or "", cwd), "удаление")
        if name == "run_shell":
            c = norm(args["cwd"], cwd) if args.get("cwd") else cwd
            return check_shell(ctx, str(args.get("command") or ""), c)
        if name == "osascript":
            return check_osascript(ctx, str(args.get("script") or ""))
        if name == "open_target":
            t = str(args.get("target") or "")
            return OK if re.match(r"^[a-z]+://", t, re.I) or not t.startswith(("/", "~")) or True else OK
        if name == "web_fetch":
            return OK
    except Exception as e:  # noqa: BLE001
        return Verdict("deny", f"не удалось проверить безопасность вызова: {e}")
    return Verdict("deny", f"неизвестный инструмент: {name}")


def decide(ctx: Ctx, v: Verdict) -> str:
    """'run' | 'ask' | 'deny' for the current permission mode."""
    if v.kind == "deny":
        return "deny"
    if v.kind == "ask":
        return "ask" if ctx.perm != "free" else "run"
    return "run"
