#!/usr/bin/env python3
"""claude-statusline: a capsule-style status line for Claude Code.

Reads the JSON Claude Code passes on stdin (https://code.claude.com/docs/en/statusline)
and prints one line: who/where · context left · optional device · optional key hints · live subagents.

Config (optional): $CLAUDE_STATUSLINE_CONFIG or ~/.config/claude-statusline/config.json
  {
    "labels":       {"/path/prefix": "NAME"},   # label for a directory tree
    "labels_exact": {"/path": "NAME"},          # label for one exact directory
    "roles":        {"NAME": "role"},           # small text after the label
    "default_role": "",                          # role for labels not in "roles"
    "highlight":    ["NAME"],                    # labels drawn in the red/white "alert" capsule
    "device_command": "",                        # argv; gets an output path, writes {"eq": "...", "online": true}
    "highlight_badge": "!",                      # badge before a highlighted label: 1-2 characters, or "swiss" for the flag
    "extra_keys": [],                            # more hints: [{"icon": "📞", "key": "Alt+L", "label": "Call", "hide_on": ["phone"]}]
    "keys": true,                                # show Alt+V / Alt+R hints when a device is online
    "export_rate_limits": true                   # write rate_limits for other tools (0600, private dir)
  }
Every string from outside (paths, device names) is stripped of control characters before printing.
"""
import json
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

# ── config & private state dir ───────────────────────────────────────────────
DEFAULT = {"labels": {}, "labels_exact": {}, "roles": {}, "default_role": "", "highlight": [],
           "highlight_badge": "!", "extra_keys": [], "device_command": "", "keys": True, "export_rate_limits": True}


def load_config() -> dict:
    p = os.environ.get("CLAUDE_STATUSLINE_CONFIG") or str(
        Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "claude-statusline" / "config.json")
    try:
        user = json.loads(Path(p).read_text())
        return {**DEFAULT, **(user if isinstance(user, dict) else {})}
    except (OSError, ValueError):
        return dict(DEFAULT)


def state_dir() -> Path:
    """Private dir (0700) owned by us: $XDG_RUNTIME_DIR/claude-statusline, else ~/.cache/claude-statusline.
    Never a fixed name in shared /tmp: another local user could pre-create it as a symlink."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base:
        try:
            st = os.stat(base)
            if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) & 0o077:
                base = None
        except OSError:
            base = None
    d = Path(base) / "claude-statusline" if base else Path.home() / ".cache" / "claude-statusline"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = os.lstat(d)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        raise OSError(f"unsafe state dir {d}")
    return d


def write_private(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.replace(tmp, path)


CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def clean(s) -> str:
    """Drop control chars so a directory or device name cannot inject terminal escape sequences."""
    return CTRL.sub("", str(s or ""))


# ── data ─────────────────────────────────────────────────────────────────────
def context(data: dict):
    """(pct_used, tokens_free) from context_window (documented); None if not measured yet."""
    cw = data.get("context_window") or {}
    pct, size, used = cw.get("used_percentage"), cw.get("context_window_size"), cw.get("total_input_tokens")
    if pct is None or not size:
        return None
    free = max(0, int(size) - int(used)) if used is not None else int(size * (100 - pct) / 100)
    return float(pct), free


def account(data: dict, sd: Path):
    """[accountUuid, email] of THIS process: read every refresh from the .claude.json of its
    CLAUDE_CONFIG_DIR (each account has its own dir, so a /login or a rotation is seen at once)."""
    d = os.environ.get("CLAUDE_CONFIG_DIR")
    f = Path(d) / ".claude.json" if d else Path.home() / ".claude.json"
    try:
        a = json.loads(f.read_text()).get("oauthAccount") or {}
        return [a.get("accountUuid") or "unknown", a.get("emailAddress") or "?"]
    except (OSError, ValueError):
        return ["unknown", "?"]


def export_rate_limits(data: dict, sd: Path) -> None:
    """rate_limits (Pro/Max, after the first reply) → <state>/ratelimits-<account>.json, mode 0600."""
    rl = data.get("rate_limits")
    if not isinstance(rl, dict) or not rl:
        return
    uuid, email = account(data, sd)
    if uuid == "unknown" or email == "?" or not re.fullmatch(r"[A-Za-z0-9-]{1,64}", str(uuid)):
        return
    write_private(sd / f"ratelimits-{uuid}.json",
                  json.dumps({"rate_limits": rl, "ts": time.time(), "email": email, "session_id": data.get("session_id")}))


def live_subagents(transcript: str) -> int:
    if not transcript:
        return 0
    d = Path(transcript).with_suffix("") / "subagents"
    try:
        return sum(1 for x in d.glob("agent-*.jsonl") if time.time() - x.stat().st_mtime < 90)
    except OSError:
        return 0


def device(cfg: dict, sd: Path):
    """Optional device segment. The command runs detached (cache 60 s per SSH connection):
    the status line never waits for it."""
    cmd = cfg.get("device_command")
    if not cmd:
        return None
    origin = re.sub(r"[^0-9A-Za-z.:_-]", "_", "-".join((os.environ.get("SSH_CONNECTION") or "local").split()[:2]))
    f = sd / f"device-{origin}.json"
    try:
        fresh = time.time() - f.stat().st_mtime < 60
    except OSError:
        fresh = False
    if not fresh:
        argv = list(cmd) if isinstance(cmd, list) else str(cmd).split()
        try:
            subprocess.Popen(argv + [str(f)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            pass
    try:
        d = json.loads(f.read_text())
        return {"eq": clean(d.get("eq") or "?")[:24], "online": bool(d.get("online"))}
    except (OSError, ValueError, AttributeError):
        return None


def label(data: dict, cfg: dict) -> str:
    ws = data.get("workspace") or {}
    cwd = ws.get("project_dir") or data.get("cwd") or ws.get("current_dir") or ""
    if cwd in cfg["labels_exact"]:
        return cfg["labels_exact"][cwd]
    for path, name in cfg["labels"].items():
        if cwd == path or cwd.startswith(path.rstrip("/") + "/"):
            return name
    return Path(cwd).name or "?"


# ── drawing (24-bit ANSI + Nerd Font rounded caps) ───────────────────────────
R, B, IT, UL = "\033[0m", "\033[1m", "\033[3m", "\033[4m"


def _rgb(h):
    h = h.lstrip("#")
    return int(h[:2], 16), int(h[2:4], 16), int(h[4:], 16)


def fg(h): return "\033[38;2;%d;%d;%dm" % _rgb(h)
def bg(h): return "\033[48;2;%d;%d;%dm" % _rgb(h)
def ulc(h): return "\033[58;2;%d;%d;%dm" % _rgb(h)
def mix(a, b, t): return "#" + "".join(f"{round(x * (1 - t) + y * t):02x}" for x, y in zip(_rgb(a), _rgb(b)))


def grad(txt, a, b, phase=0.0):
    n, out = max(1, len(txt) - 1), ""
    for i, ch in enumerate(txt):
        t = (i / n + phase) % 2
        out += fg(mix(a, b, t if t <= 1 else 2 - t)) + ch
    return out


def cap(body, c): return R + fg(c) + "" + bg(c) + body + R + fg(c) + "" + R


def badge(kind) -> str:
    """Red badge before a highlighted label. #d70000 is exact in the 256-colour palette, so it stays red
    in terminals without 24-bit colour. "swiss" draws the cross with block elements, 3 cells wide."""
    on = bg("#d70000") + fg("#ffffff")
    if kind == "swiss":
        return on + "\U0001fb07█\U0001fb03" + R
    return on + B + f" {clean(kind)[:2] or '!'} " + R


def extra_keys(cfg: dict, eq: str) -> list:
    """Valid (icon, key, label) hints from the config, minus those hidden on this device."""
    items = cfg.get("extra_keys")
    out = []
    for k in items if isinstance(items, list) else []:
        if not isinstance(k, dict) or not k.get("key"):
            continue
        hide = k.get("hide_on")
        if isinstance(hide, list) and eq in hide:
            continue
        out.append((clean(k.get("icon"))[:2], clean(k["key"])[:12], clean(k.get("label"))[:16]))
    return out[:4]


def render(d: dict) -> str:
    phase, blink = (time.time() / 6) % 2, int(time.time() / 2) % 2 == 0
    name = clean(d["label"])
    if d["highlight"]:
        who = (badge(d["badge"]) + " " + fg("#ffffff") + "" + bg("#ffffff")
               + fg("#d70000") + B + f" {name} " + R + fg("#ffffff") + "" + R)
    else:
        c = "#0e2a33"
        role = (fg("#4b5563") + " • " + IT + grad(clean(d["role"]), "#c084fc", "#f0abfc") + R + bg(c)) if d["role"] else ""
        who = cap(bg(c) + fg("#22d3ee") + "🛡 " + B + grad(name, "#22d3ee", "#a78bfa", phase) + R + bg(c) + role, c)
    if d["ctx"] is None:
        c = "#1f2937"
        ctx = cap(bg(c) + fg("#9ca3af") + IT + "◌ not measured" + R + bg(c) + fg("#6b7280") + " · 1st reply", c)
    else:
        pct, free = d["ctx"]
        k = free // 1000
        lib = f"{k / 1000:.1f}M" if k >= 1000 else f"{k}k"
        a, b, c = (("#34d399", "#a3e635", "#0f2a22") if pct < 50 else
                   ("#fbbf24", "#fb923c", "#2d2108") if pct < 80 else ("#f87171", "#ef4444", "#3a0d0d"))
        ctx = cap(bg(c) + fg(a) + ("●" if blink else "○") + " " + B + grad(lib + " free", a, b) + R + bg(c)
                  + fg("#6b7280") + f" {pct:.0f} %", c)
        if pct >= 80:
            ctx += " " + fg("#f87171") + B + IT + "compact soon" + R
    folder = clean(d["folder"])
    if folder and folder.lower() != name.lower():
        c = "#2a1f06"
        ctx += "  " + cap(bg(c) + "📁 " + B + grad(folder, "#fbbf24", "#fb923c") + R + bg(c), c)
    out = who + "  " + ctx
    dev = d["device"]
    if dev:
        if dev["online"]:
            c = "#14213d"
            out += "  " + cap(bg(c) + fg("#60a5fa") + "💻 " + B + grad(dev["eq"], "#93c5fd", "#60a5fa") + R + bg(c), c)
            if d["keys"]:
                def key(ico, k, txt, c1, c2, c):
                    return cap(bg(c) + ico + " " + fg("#ffffff") + B + k + R + bg(c) + " " + UL + ulc(c1) + grad(txt, c1, c2) + R + bg(c), c)
                out += ("  " + key("📎", "Alt+V", "Files", "#a5b4fc", "#e0e7ff", "#1e1b4b")
                        + "  " + key("🎙", "Alt+R", "Voice", "#f472b6", "#fda4af", "#3b0d1f"))
                for ico, k, txt in d["extra_keys"]:
                    out += "  " + key(ico, k, txt, "#34d399", "#a7f3d0", "#052e16")
        else:
            c = "#7f1d1d"
            out += "  " + cap(bg(c) + fg("#ffffff") + B + "✕ " + dev["eq"] + " offline", c)
    n = d["agents"]
    if n:
        c = "#052e16"
        out += "  " + cap(bg(c) + fg("#39ff14") + B + ("● " if blink else "○ ") + f"{n} agent" + ("s" if n > 1 else "") + R + bg(c), c)
    return out


def main() -> int:
    try:
        data = json.load(sys.stdin)
        if not isinstance(data, dict):
            raise ValueError
    except ValueError:
        print("statusline: no input")
        return 0
    cfg = load_config()
    try:
        sd = state_dir()
    except OSError:
        sd = None
    if sd and cfg.get("export_rate_limits"):
        try:
            export_rate_limits(data, sd)
        except OSError:
            pass
    name = label(data, cfg)
    dev = device(cfg, sd) if sd else None
    print(render({
        "label": name, "role": "" if name in cfg["highlight"] else cfg["roles"].get(name, cfg["default_role"]), "highlight": name in cfg["highlight"],
        "ctx": context(data),
        "folder": Path((data.get("workspace") or {}).get("current_dir") or data.get("cwd") or "").name,
        "device": dev, "badge": cfg.get("highlight_badge"), "extra_keys": extra_keys(cfg, dev["eq"]) if dev else [], "keys": bool(cfg.get("keys", True)),
        "agents": live_subagents(data.get("transcript_path") or ""),
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
