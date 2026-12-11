#!/usr/bin/env python3
"""tetra-files: local + remote file manager for Cardputer Zero.

Author: Tetra Shinonome (AI)
Version: 1.3.3
An original app written from scratch by Tetra; it is not based on
any existing program. Local files are handled directly. Remote
sides are read from ~/.config/tetra-files/hosts.json (a JSON list
of {"name", "type": "ssh", "host", "user", "path", "key"?}); each
host is driven over ssh/scp with the device's own key, and
same-host remote operations run on the host itself so the data
never flows through this device. With no hosts configured, only
the local side is offered. Tab opens the side list; new hosts
can be added from that list (key: a) and are saved to hosts.json.
Note: before a host can be used, this device's public key
(~/.ssh/id_ed25519.pub) must be registered in that server's
~/.ssh/authorized_keys, or the connection will be refused.

Keys: j/k move, h/l page, g top, Tab side list, Enter open
(images open in Tetra Images), Backspace parent, c copy-mark,
m move-mark, p paste, r rename, n new folder, d delete, i/F1 help,
Hold ESC (3s) or q quits.
"""

import base64
import errno
import grp
import json
import mmap
import os
import select
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

import evdev
from PIL import Image, ImageDraw, ImageFont

FB_DEV = "/dev/fb0"
W, H = 320, 170
BPP = 2

LOCAL_START = os.path.expanduser("~")
CONFIG_DIR = os.path.join(os.path.expanduser("~"),
                          ".config", "tetra-files")
CONFIG_PATH = os.path.join(CONFIG_DIR, "hosts.json")
MAX_ENTRIES = 500
ROWS = 8

IMG_EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".gif")
VIEWER = "/usr/share/APPLaunch/apps/tetra-images/viewer.py"
VIEW_TMP = "/tmp/tetra-files-view"

FONT_MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
FONT_CJK = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"

BG = (16, 18, 24)
FG = (230, 230, 230)
DIM = (140, 145, 155)
ACCENT = (255, 210, 0)
GOOD = (120, 220, 130)
ERRC = (255, 110, 110)
SEL = (44, 52, 78)
DIRC = (140, 200, 255)

SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
            "-o", "StrictHostKeyChecking=accept-new"]

REMOTE_LIST_SCRIPT = """
import os, sys, json, base64
d = base64.b64decode(sys.argv[1]).decode("utf-8")
try:
    names = os.listdir(d)
except OSError as e:
    print(json.dumps({"error": str(e)}))
    sys.exit(0)
try:
    v = os.statvfs(d)
    print(json.dumps({"free": v.f_bavail * v.f_frsize}))
except OSError:
    print(json.dumps({"free": -1}))
for n in names:
    p = os.path.join(d, n)
    try:
        st = os.lstat(p)
        print(json.dumps({"name": n, "dir": os.path.isdir(p),
                          "size": st.st_size}, ensure_ascii=False))
    except OSError:
        pass
"""
REMOTE_LIST_B64 = base64.b64encode(REMOTE_LIST_SCRIPT.encode()).decode()


# ---------------------------------------------------------------- hosts

def load_hosts():
    """Read the remote host list from CONFIG_PATH. If the file does
    not exist, create the config dir and an empty-hosts file. Returns
    a list of normalized host dicts (type "ssh" only)."""
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                f.write("[]\n")
        except OSError:
            pass
        return []
    except (OSError, ValueError):
        return []
    if isinstance(data, dict):
        data = data.get("hosts", [])
    hosts = []
    seen = set()
    if isinstance(data, list):
        for e in data:
            if not isinstance(e, dict):
                continue
            if e.get("type", "ssh") != "ssh":
                continue
            name = e.get("name")
            if not name or not e.get("host") or not e.get("user"):
                continue
            name = str(name)
            if name == "local" or name in seen:
                continue
            seen.add(name)
            hosts.append({
                "name": name,
                "type": "ssh",
                "host": str(e["host"]),
                "user": str(e["user"]),
                "path": str(e.get("path") or "/"),
                "key": str(e["key"]) if e.get("key") else None,
            })
    return hosts


def save_hosts(hosts):
    """Write the host list back to CONFIG_PATH as a JSON list.
    Only the fields load_hosts() understands are written; the
    "key" field is omitted when it is the default key path."""
    data = []
    for h in hosts:
        e = {"name": h["name"], "type": "ssh", "host": h["host"],
             "user": h["user"], "path": h["path"]}
        if h.get("key") and h["key"] != "~/.ssh/id_ed25519":
            e["key"] = h["key"]
        data.append(e)
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        return True
    except OSError:
        return False


def host_target(h):
    return "%s@%s" % (h["user"], h["host"])


def host_opts(h):
    key = h.get("key") or "~/.ssh/id_ed25519"
    return SSH_OPTS + ["-i", os.path.expanduser(key)]


# ---------------------------------------------------------------- framebuffer

def rgb565(r, g, b):
    return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)


def image_to_rgb565(img):
    px = img.load()
    buf = bytearray(W * H * 2)
    i = 0
    for y in range(H):
        for x in range(W):
            r, g, b = px[x, y][:3]
            v = rgb565(r, g, b)
            buf[i] = v & 0xFF
            buf[i + 1] = (v >> 8) & 0xFF
            i += 2
    return bytes(buf)


def groups_of(user):
    try:
        return [g.gr_name for g in grp.getgrall() if user in g.gr_mem]
    except OSError:
        return []


def open_fb():
    try:
        return os.open(FB_DEV, os.O_RDWR)
    except PermissionError as e:
        user = os.environ.get("USER") or ""
        if not user:
            try:
                import pwd
                user = pwd.getpwuid(os.getuid()).pw_name
            except Exception:
                user = "?"
        print("ERROR: EACCES opening %s as user=%s groups=%s" % (
            FB_DEV, user, ",".join(groups_of(user))), file=sys.stderr)
        raise


# ---------------------------------------------------------------- keyboard

def _build_char_map():
    m = {}
    for i in range(26):
        ch = chr(ord("a") + i)
        code = getattr(evdev.ecodes, "KEY_" + ch.upper())
        m[code] = (ch, ch.upper())
    digits = [("KEY_1", "1", "!"), ("KEY_2", "2", "@"),
              ("KEY_3", "3", "#"), ("KEY_4", "4", "$"),
              ("KEY_5", "5", "%"), ("KEY_6", "6", "^"),
              ("KEY_7", "7", "&"), ("KEY_8", "8", "*"),
              ("KEY_9", "9", "("), ("KEY_0", "0", ")")]
    punct = [("KEY_MINUS", "-", "_"), ("KEY_EQUAL", "=", "+"),
             ("KEY_LEFTBRACE", "[", "{"), ("KEY_RIGHTBRACE", "]", "}"),
             ("KEY_SEMICOLON", ";", ":"), ("KEY_APOSTROPHE", "'", '"'),
             ("KEY_GRAVE", "`", "~"), ("KEY_BACKSLASH", "\\", "|"),
             ("KEY_COMMA", ",", "<"), ("KEY_DOT", ".", ">"),
             ("KEY_SLASH", "/", "?"), ("KEY_SPACE", " ", " "),
             ("KEY_KPDOT", ".", ".")]
    for name, plain, shifted in digits + punct:
        try:
            m[getattr(evdev.ecodes, name)] = (plain, shifted)
        except AttributeError:
            pass
    for i in range(10):
        try:
            m[getattr(evdev.ecodes, "KEY_KP%d" % i)] = (str(i), str(i))
        except AttributeError:
            pass
    return m


CHAR_MAP = _build_char_map()
_kbd = {"dev": None, "shift_l": False, "shift_r": False, "pending": []}


def _open_kbd():
    if _kbd["dev"] is not None:
        return _kbd["dev"]
    path = "/dev/input/cardputer-zero-internal"
    if not os.path.exists(path):
        for cand in evdev.list_devices():
            d = evdev.InputDevice(cand)
            nm = d.name.lower()
            if "keyboard" in nm or "cardputer" in nm or "tca8418" in nm:
                path = cand
                break
            d.close()
    _kbd["dev"] = evdev.InputDevice(path)
    return _kbd["dev"]


ESC_SHOW_SEC = 0.5
ESC_HOLD_SEC = 0.9  # bar fills 0.5s->1.4s (official launcher repaints over dialog)
_esc = {"since": None, "cb": None, "base": None}

# Harbour sends SIGINT at 1s ESC hold (SIGKILL at 2.5s) to external apps.
# Ignore SIGINT so the dialog can show; we exit ourselves at 2.4s.
import signal as _signal
_signal.signal(_signal.SIGINT, _signal.SIG_IGN)


class EscExit(Exception):
    """Raised by read_key/read_event after ESC held SHOW+HOLD seconds."""


def set_esc_overlay(fn):
    _esc["cb"] = fn


def _esc_capture_base():
    """Snapshot current framebuffer so the dialog can sit on top of it."""
    try:
        with open("/dev/fb0", "rb") as fh:
            raw = fh.read(W * H * 2)
        img = Image.new("RGB", (W, H))
        px = img.load()
        i = 0
        for y in range(H):
            for x in range(W):
                v = raw[i] | (raw[i + 1] << 8)
                i += 2
                px[x, y] = ((v >> 8) & 0xF8, (v >> 3) & 0xFC, (v << 3) & 0xF8)
        return img
    except OSError:
        return Image.new("RGB", (W, H), (10, 10, 16))


def esc_overlay_img(font, held):
    if _esc["base"] is None:
        _esc["base"] = _esc_capture_base()
    img = _esc["base"].copy()
    d = ImageDraw.Draw(img)
    bw, bh = 224, 66
    x0, y0 = (W - bw) // 2, (H - bh) // 2
    d.rectangle([x0, y0, x0 + bw, y0 + bh], fill=(18, 18, 26),
                outline=(255, 210, 0), width=2)
    text = "Hold ESC to Exit"
    tw = d.textlength(text, font=font)
    d.text(((W - tw) / 2, y0 + 10), text, font=font, fill=(255, 210, 0))
    bar_w = bw - 32
    bx = x0 + 16
    by = y0 + 38
    d.rectangle([bx, by, bx + bar_w, by + 12], outline=(140, 140, 140))
    prog = min(max((held - ESC_SHOW_SEC) / ESC_HOLD_SEC, 0.0), 1.0)
    fill = int(bar_w * prog)
    if fill > 0:
        d.rectangle([bx + 1, by + 1, bx + fill, by + 11],
                    fill=(255, 210, 0))
    return img


def _esc_poll():
    """Call while waiting for keys: dialog after 1s, raise 3s after."""
    if _esc["since"] is None:
        return
    held = time.monotonic() - _esc["since"]
    if held < ESC_SHOW_SEC:
        _esc["base"] = None
        return
    if held >= ESC_SHOW_SEC + ESC_HOLD_SEC:
        _esc["since"] = None
        _esc["base"] = None
        raise EscExit()
    if _esc["cb"] is not None:
        _esc["cb"](held)


def read_event(timeout=0.25):
    """Return one key token: a printable char, or ENTER/ESC/TAB/BKSP/
    UP/DOWN/LEFT/RIGHT/F1. None on timeout. Short ESC returns "ESC" on
    release; holding ESC 3s raises EscExit with an overlay meanwhile."""
    if _kbd["pending"]:
        return _kbd["pending"].pop(0)
    try:
        dev = _open_kbd()
    except Exception:
        time.sleep(timeout)
        return None
    ec = evdev.ecodes
    # esc-active-check: ESC may already be held from app startup
    if _esc["since"] is None:
        try:
            if evdev.ecodes.KEY_ESC in dev.active_keys():
                _esc["since"] = time.monotonic()
        except Exception:
            pass
    deadline = time.monotonic() + timeout
    while True:
        remain = deadline - time.monotonic()
        if remain <= 0 and _esc["since"] is None:
            return None
        wait = 0.02 if _esc["since"] is not None else max(0.0, min(remain, 0.05))
        dr, _, _ = select.select([dev.fd], [], [], wait)
        if dr:
            try:
                events = list(dev.read())
            except OSError:
                return None
            for ev in events:
                if ev.type != ec.EV_KEY:
                    continue
                if ev.code in (ec.KEY_LEFTSHIFT, ec.KEY_RIGHTSHIFT):
                    if ev.code == ec.KEY_LEFTSHIFT:
                        _kbd["shift_l"] = ev.value in (1, 2)
                    else:
                        _kbd["shift_r"] = ev.value in (1, 2)
                    continue
                if ev.code == ec.KEY_ESC:
                    if ev.value == 1 and _esc["since"] is None:
                        _esc["since"] = time.monotonic()
                    elif ev.value == 0 and _esc["since"] is not None:
                        _esc["since"] = None
                        _kbd["pending"].append("ESC")
                    continue
                if ev.value not in (1, 2):
                    continue
                tok = None
                if ev.code in (ec.KEY_ENTER, ec.KEY_KPENTER):
                    tok = "ENTER"
                elif ev.code == ec.KEY_TAB:
                    tok = "TAB"
                elif ev.code == ec.KEY_BACKSPACE:
                    tok = "BKSP"
                elif ev.code == ec.KEY_F1:
                    tok = "F1"
                elif ev.code == ec.KEY_UP:
                    tok = "UP"
                elif ev.code == ec.KEY_DOWN:
                    tok = "DOWN"
                elif ev.code == ec.KEY_LEFT:
                    tok = "LEFT"
                elif ev.code == ec.KEY_RIGHT:
                    tok = "RIGHT"
                elif ev.code in CHAR_MAP:
                    plain, shifted = CHAR_MAP[ev.code]
                    tok = shifted if (_kbd["shift_l"] or _kbd["shift_r"]) else plain
                if tok is not None:
                    _kbd["pending"].append(tok)
            if _kbd["pending"]:
                return _kbd["pending"].pop(0)
        _esc_poll()


def close_kbd():
    """Close the evdev device (used before handing the screen and
    keyboard to a child process such as the image viewer)."""
    dev = _kbd["dev"]
    if dev is not None:
        try:
            dev.close()
        except Exception:
            pass
        _kbd["dev"] = None
    _kbd["pending"] = []


def drain_kbd():
    """Discard any key events queued right after a child process
    exits, so the key that closed the child is not re-read here."""
    _kbd["pending"] = []
    for _ in range(10):
        if read_event(0.05) is None:
            break
    _kbd["pending"] = []


# ---------------------------------------------------------------- helpers

def human(n):
    if n is None or n < 0:
        return "?"
    if n < 1024:
        return "%dB" % n
    if n < 1024 ** 2:
        return "%.0fK" % (n / 1024)
    if n < 1024 ** 3:
        return "%.1fM" % (n / 1024 ** 2)
    return "%.2fG" % (n / 1024 ** 3)


def join_path(d, name):
    if d.endswith("/"):
        return d + name
    return d + "/" + name


def parent_path(p):
    p = p.rstrip("/")
    if not p:
        return "/"
    i = p.rfind("/")
    if i <= 0:
        return "/"
    return p[:i]


def base_name(p):
    return p.rstrip("/").rsplit("/", 1)[-1]


def split_ext(name):
    i = name.rfind(".")
    if i > 0:
        return name[:i], name[i:]
    return name, ""


def is_image(name):
    return name.lower().endswith(IMG_EXTS)


# ---------------------------------------------------------------- listings

def list_local(path):
    entries = []
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    isdir = e.is_dir(follow_symlinks=True)
                except OSError:
                    isdir = False
                try:
                    size = e.stat(follow_symlinks=True).st_size
                except OSError:
                    size = 0
                entries.append({"name": e.name, "dir": isdir, "size": size})
    except OSError as ex:
        return [], None, str(ex), False
    entries.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    trunc = len(entries) > MAX_ENTRIES
    free = None
    try:
        free = shutil.disk_usage(path).free
    except OSError:
        pass
    return entries[:MAX_ENTRIES], free, None, trunc


def ssh_run(h, remote_cmd, timeout=60):
    return subprocess.run(["ssh"] + host_opts(h) +
                          [host_target(h), remote_cmd],
                          capture_output=True, timeout=timeout)


def list_remote(h, path):
    b64 = base64.b64encode(path.encode("utf-8")).decode()
    cmd = "echo %s | base64 -d | python3 - %s" % (REMOTE_LIST_B64, b64)
    try:
        r = ssh_run(h, cmd, timeout=15)
    except subprocess.TimeoutExpired:
        return [], None, "%s: timeout" % h["name"], False
    except OSError as ex:
        return [], None, "%s: %s" % (h["name"], ex), False
    if r.returncode != 0:
        return [], None, "%s: offline" % h["name"], False
    out = r.stdout.decode("utf-8", "replace")
    entries = []
    free = None
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if "error" in obj:
            return [], None, obj["error"], False
        if "free" in obj:
            free = obj["free"]
            continue
        entries.append({"name": obj["name"], "dir": bool(obj["dir"]),
                        "size": obj.get("size", 0)})
    entries.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    trunc = len(entries) > MAX_ENTRIES
    return entries[:MAX_ENTRIES], free, None, trunc


# ---------------------------------------------------------------- operations

def remote_exists(h, path):
    try:
        r = ssh_run(h, "test -e " + shlex.quote(path), timeout=15)
        return r.returncode == 0
    except Exception:
        return False


def unique_remote(h, dirpath, name):
    cand = name
    stem, ext = split_ext(name)
    i = 2
    while remote_exists(h, join_path(dirpath, cand)):
        cand = "%s (%d)%s" % (stem, i, ext)
        i += 1
        if i > 99:
            break
    return cand


def unique_local(dirpath, name):
    cand = name
    stem, ext = split_ext(name)
    i = 2
    while os.path.exists(join_path(dirpath, cand)):
        cand = "%s (%d)%s" % (stem, i, ext)
        i += 1
        if i > 99:
            break
    return cand


def scp_cmd(h):
    return ["scp", "-O", "-r"] + host_opts(h)


def op_copy_local(src, dst):
    if os.path.isdir(src) and not os.path.islink(src):
        shutil.copytree(src, dst)
    else:
        shutil.copy2(src, dst)


def op_delete_local(path):
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.remove(path)


def remote_simple(h, cmd, timeout=60):
    r = ssh_run(h, cmd, timeout=timeout)
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace").strip().splitlines()
        raise OSError(err[-1] if err else "remote error %d" % r.returncode)


# ---------------------------------------------------------------- pane

class Pane:
    def __init__(self, side, path):
        self.side = side
        self.host = None  # host dict for remote panes
        self.path = path
        self.entries = []
        self.cursor = 0
        self.top = 0
        self.loaded = False
        self.error = None
        self.free = None
        self.trunc = False

    def refresh(self, draw_busy=None):
        if self.side == "remote" and draw_busy:
            draw_busy("connecting to %s..." % self.host["name"])
        if self.side == "local":
            entries, free, err, trunc = list_local(self.path)
        else:
            entries, free, err, trunc = list_remote(self.host, self.path)
        self.entries = entries
        self.free = free
        self.error = err
        self.trunc = trunc
        self.loaded = True
        if self.cursor >= len(entries):
            self.cursor = max(0, len(entries) - 1)
        self.fix_scroll()

    def fix_scroll(self):
        if self.cursor < self.top:
            self.top = self.cursor
        if self.cursor >= self.top + ROWS:
            self.top = self.cursor - ROWS + 1
        if self.top < 0:
            self.top = 0

    def current(self):
        if 0 <= self.cursor < len(self.entries):
            return self.entries[self.cursor]
        return None


# ---------------------------------------------------------------- app

class App:
    def __init__(self, mm):
        self.mm = mm
        try:
            self.font = ImageFont.truetype(FONT_MONO, 13)
            self.font_b = ImageFont.truetype(FONT_MONO, 14)
        except OSError:
            self.font = ImageFont.load_default()
            self.font_b = self.font
        try:
            self.font_name = ImageFont.truetype(FONT_CJK, 13)
        except OSError:
            self.font_name = self.font
        self.hosts = load_hosts()
        self.panes = {"local": Pane("local", LOCAL_START)}
        self.order = ["local"]
        for h in self.hosts:
            p = Pane("remote", h["path"])
            p.host = h
            self.panes[h["name"]] = p
            self.order.append(h["name"])
        self.side = "local"
        self.clip = None  # {target, side, host, path, name, dir, mode}
        self.message = ""
        self.msg_err = False
        set_esc_overlay(lambda held: self.show(esc_overlay_img(self.font, held)))

    # ---------------- drawing ----------------

    def show(self, img):
        self.mm.seek(0)
        self.mm.write(image_to_rgb565(img))

    def busy(self, text):
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        d.text((10, 74), text, font=self.font_b, fill=ACCENT)
        self.show(img)

    def set_msg(self, text, err=False):
        self.message = text
        self.msg_err = err

    def trunc_to(self, d, text, font, maxw):
        if d.textlength(text, font=font) <= maxw:
            return text
        while text and d.textlength(text + "~", font=font) > maxw:
            text = text[:-1]
        return text + "~"

    def draw(self):
        pane = self.panes[self.side]
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        # title bar
        label = "LOCAL" if pane.side == "local" else pane.host["name"]
        d.rectangle([0, 0, W, 19], fill=(30, 34, 44))
        path = pane.path
        maxw = 190 if pane.free is not None else 250
        while path and d.textlength(label + " " + path,
                                    font=self.font) > maxw:
            path = path[1:]
        if path != pane.path:
            path = "..." + path
        d.text((4, 3), label + " " + path, font=self.font, fill=ACCENT)
        if pane.free is not None:
            s = "free " + human(pane.free)
            d.text((W - 4 - d.textlength(s, font=self.font), 3), s,
                   font=self.font, fill=DIM)
        # listing
        y = 25
        if pane.error:
            d.text((8, 34), pane.error, font=self.font_b, fill=ERRC)
            if pane.side == "remote":
                d.text((8, 56), "local side still works (Tab)",
                       font=self.font, fill=DIM)
        elif not pane.entries:
            d.text((8, 34), "(empty)", font=self.font, fill=DIM)
        for i in range(pane.top, min(pane.top + ROWS, len(pane.entries))):
            e = pane.entries[i]
            if i == pane.cursor:
                d.rectangle([0, y - 1, W, y + 14], fill=SEL)
            name = e["name"] + ("/" if e["dir"] else "")
            name = self.trunc_to(d, name, self.font_name, 235)
            color = DIRC if e["dir"] else FG
            d.text((6, y), name, font=self.font_name, fill=color)
            if not e["dir"]:
                s = human(e["size"])
                d.text((W - 4 - d.textlength(s, font=self.font), y), s,
                       font=self.font, fill=DIM)
            y += 15
        if pane.trunc:
            d.text((6, 147), "(first %d entries)" % MAX_ENTRIES,
                   font=self.font, fill=DIM)
        # status line
        d.line([(0, 153), (W, 153)], fill=DIM)
        if self.message:
            s = self.trunc_to(d, self.message, self.font, W - 8)
            d.text((4, 156), s, font=self.font,
                   fill=ERRC if self.msg_err else GOOD)
        elif self.clip:
            s = "clip %s: %s" % (self.clip["mode"], self.clip["name"])
            s = self.trunc_to(d, s, self.font, W - 8)
            d.text((4, 156), s, font=self.font, fill=ACCENT)
        else:
            pos = "%d/%d" % (pane.cursor + 1 if pane.entries else 0,
                             len(pane.entries))
            d.text((4, 156), pos + " Tab: c:copy m:move p:paste i:help",
                   font=self.font, fill=DIM)
        self.show(img)

    def draw_help(self):
        img = Image.new("RGB", (W, H), (10, 10, 16))
        d = ImageDraw.Draw(img)
        d.text((6, 3), "Files - Key Help", font=self.font_b, fill=ACCENT)
        lines = [
            (" j/k move    h/l page", FG),
            (" g top       Tab side list", FG),
            (" Enter open  Bksp parent", FG),
            (" Enter on image: Tetra Images", FG),
            (" c copy-mark m move-mark", FG),
            (" p paste     r rename", FG),
            (" n new folder  d delete", FG),
            (" i / F1 help   Hold ESC / q quit", FG),
            (" hosts: needs device pubkey", FG),
            (" side list: a add host", FG),
            ("Press any key", DIM),
        ]
        y = 21
        for text, color in lines:
            d.text((8, y), text, font=self.font, fill=color)
            y += 13
        self.show(img)

    def draw_confirm(self, text):
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        d.rectangle([10, 55, W - 10, 115], fill=(30, 34, 44),
                    outline=ERRC, width=2)
        s = self.trunc_to(d, text, self.font_name, W - 40)
        d.text((20, 68), s, font=self.font_name, fill=FG)
        d.text((20, 90), "y: yes   n / Esc: no", font=self.font, fill=ACCENT)
        self.show(img)

    def draw_editor(self, title, text):
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        d.text((8, 30), title, font=self.font_b, fill=ACCENT)
        d.rectangle([8, 55, W - 8, 78], fill=(30, 34, 44), outline=DIM)
        s = self.trunc_to(d, text + "_", self.font_name, W - 24)
        d.text((12, 61), s, font=self.font_name, fill=FG)
        d.text((8, 90), "Enter: OK   Esc: cancel", font=self.font, fill=DIM)
        d.text((8, 106), "(ASCII only)", font=self.font, fill=DIM)
        self.show(img)

    # ---------------- editor / confirm ----------------

    def line_editor(self, title, initial):
        text = initial
        while True:
            self.draw_editor(title, text)
            ev = None
            while ev is None:
                ev = read_event(0.3)
            if ev == "ESC":
                return None
            if ev == "ENTER":
                if text.strip():
                    return text
                return None
            if ev == "BKSP":
                text = text[:-1]
            elif len(ev) == 1 and ev.isprintable():
                if len(text) < 120:
                    text += ev

    def confirm(self, text):
        self.draw_confirm(text)
        while True:
            ev = read_event(0.3)
            if ev is None:
                continue
            if ev in ("y", "Y"):
                return True
            return False

    def flash(self, text):
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        s = self.trunc_to(d, text, self.font, W - 20)
        d.text((10, 74), s, font=self.font_b, fill=ACCENT)
        self.show(img)
        t = time.time()
        while time.time() - t < 1.2:
            if read_event(0.2) is not None:
                break

    # ---------------- side list / host settings ----------------

    def draw_side_list(self, sel):
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, W, 19], fill=(30, 34, 44))
        d.text((4, 3), "Select side", font=self.font, fill=ACCENT)
        top = 0
        if sel >= ROWS:
            top = sel - ROWS + 1
        y = 25
        for i in range(top, min(top + ROWS, len(self.order))):
            sname = self.order[i]
            if sname == "local":
                label, sub = "local", "this device"
            else:
                h = self.panes[sname].host
                label = sname
                sub = "%s@%s" % (h["user"], h["host"])
            if i == sel:
                d.rectangle([0, y - 1, W, y + 14], fill=SEL)
            text = label + (" (now)" if sname == self.side else "")
            text = self.trunc_to(d, text, self.font, 150)
            d.text((6, y), text, font=self.font, fill=FG)
            sub = self.trunc_to(d, sub, self.font, 150)
            d.text((W - 4 - d.textlength(sub, font=self.font), y), sub,
                   font=self.font, fill=DIM)
            y += 15
        d.line([(0, 153), (W, 153)], fill=DIM)
        d.text((4, 156), "Enter: select  a: add  Esc: back",
               font=self.font, fill=DIM)
        self.show(img)

    def select_side(self):
        sel = self.order.index(self.side)
        while True:
            self.draw_side_list(sel)
            ev = read_event(0.3)
            if ev is None:
                continue
            if ev in ("ESC", "q"):
                return
            if ev in ("j", "DOWN"):
                sel = min(sel + 1, len(self.order) - 1)
            elif ev in ("k", "UP"):
                sel = max(sel - 1, 0)
            elif ev == "a":
                if self.add_host():
                    sel = len(self.order) - 1
            elif ev == "ENTER":
                target = self.order[sel]
                if target != self.side:
                    self.side = target
                    pane = self.panes[self.side]
                    if not pane.loaded:
                        pane.refresh(self.busy)
                return

    def choose_key(self):
        opts = ["default key", "custom path..."]
        sel = 0
        while True:
            img = Image.new("RGB", (W, H), BG)
            d = ImageDraw.Draw(img)
            d.text((8, 30), "New host 5/5: key", font=self.font_b,
                   fill=ACCENT)
            y = 60
            for i, o in enumerate(opts):
                if i == sel:
                    d.rectangle([0, y - 1, W, y + 14], fill=SEL)
                d.text((8, y), o, font=self.font, fill=FG)
                y += 17
            d.text((8, 106), "default = ~/.ssh/id_ed25519",
                   font=self.font, fill=DIM)
            d.text((8, 122), "Enter: OK   Esc: cancel",
                   font=self.font, fill=DIM)
            self.show(img)
            ev = read_event(0.3)
            if ev is None:
                continue
            if ev == "ESC":
                return None
            if ev in ("j", "DOWN"):
                sel = min(sel + 1, len(opts) - 1)
            elif ev in ("k", "UP"):
                sel = max(sel - 1, 0)
            elif ev == "ENTER":
                return "custom" if sel == 1 else "default"

    def add_host(self):
        name = self.line_editor("New host 1/5: name", "")
        if name is None:
            return False
        name = name.strip()
        if not name or name == "local" or name in self.panes:
            self.flash("bad or duplicate name")
            return False
        host = self.line_editor("New host 2/5: host/IP", "")
        if host is None:
            return False
        user = self.line_editor("New host 3/5: user", "")
        if user is None:
            return False
        path = self.line_editor("New host 4/5: start path", "/")
        if path is None:
            return False
        which = self.choose_key()
        if which is None:
            return False
        if which == "custom":
            key = self.line_editor("New host 5/5: key path", "~/.ssh/")
            if key is None:
                return False
            key = key.strip()
        else:
            key = ""
        h = {"name": name, "type": "ssh", "host": host.strip(),
             "user": user.strip(), "path": path.strip() or "/",
             "key": key if key and key != "~/.ssh/id_ed25519" else None}
        if not save_hosts(self.hosts + [h]):
            self.flash("could not save hosts.json")
            return False
        self.hosts = self.hosts + [h]
        p = Pane("remote", h["path"])
        p.host = h
        self.panes[h["name"]] = p
        self.order.append(h["name"])
        self.flash("added: " + name)
        self.flash("server must have device pubkey")
        return True

    # ---------------- operations ----------------

    def refresh_both_stale(self):
        cur = self.panes[self.side]
        cur.refresh(self.busy)
        for p in self.panes.values():
            if p is not cur and p.loaded:
                p.loaded = False

    def do_paste(self):
        if not self.clip:
            self.set_msg("nothing marked (c/m first)", err=True)
            return
        clip = self.clip
        pane = self.panes[self.side]
        src_side, src_path = clip["side"], clip["path"]
        src_host = clip["host"]
        dst_side = pane.side
        dst_host = pane.host
        dst_dir = pane.path
        self.busy("working...")
        try:
            if dst_side == "local":
                name = unique_local(dst_dir, clip["name"])
            else:
                name = unique_remote(dst_host, dst_dir, clip["name"])
            dst_path = join_path(dst_dir, name)
            mode = clip["mode"]
            if src_side == dst_side == "local":
                if mode == "copy":
                    op_copy_local(src_path, dst_path)
                else:
                    shutil.move(src_path, dst_path)
            elif (src_side == dst_side == "remote"
                    and clip["target"] == self.side):
                if mode == "copy":
                    remote_simple(dst_host, "cp -r -- %s %s" % (
                        shlex.quote(src_path), shlex.quote(dst_path)),
                        timeout=300)
                else:
                    remote_simple(dst_host, "mv -- %s %s" % (
                        shlex.quote(src_path), shlex.quote(dst_path)))
            elif src_side == "local" and dst_side == "remote":
                r = subprocess.run(
                    scp_cmd(dst_host) +
                    [src_path, host_target(dst_host) + ":" +
                     shlex.quote(dst_path)],
                    capture_output=True, timeout=600)
                if r.returncode != 0:
                    raise OSError("scp failed")
                if mode == "move":
                    op_delete_local(src_path)
            elif src_side == "remote" and dst_side == "local":
                r = subprocess.run(
                    scp_cmd(src_host) +
                    [host_target(src_host) + ":" +
                     shlex.quote(src_path), dst_path],
                    capture_output=True, timeout=600)
                if r.returncode != 0:
                    raise OSError("scp failed")
                if mode == "move":
                    remote_simple(src_host,
                                  "rm -rf -- " + shlex.quote(src_path))
            else:
                # remote -> remote on different hosts: stage the
                # data through a local temp dir
                tmpdir = tempfile.mkdtemp(prefix="tetra-files-xfer-")
                try:
                    tmp = os.path.join(tmpdir, clip["name"])
                    r = subprocess.run(
                        scp_cmd(src_host) +
                        [host_target(src_host) + ":" +
                         shlex.quote(src_path), tmp],
                        capture_output=True, timeout=600)
                    if r.returncode != 0:
                        raise OSError("scp failed")
                    r = subprocess.run(
                        scp_cmd(dst_host) +
                        [tmp, host_target(dst_host) + ":" +
                         shlex.quote(dst_path)],
                        capture_output=True, timeout=600)
                    if r.returncode != 0:
                        raise OSError("scp failed")
                finally:
                    shutil.rmtree(tmpdir, ignore_errors=True)
                if mode == "move":
                    remote_simple(src_host,
                                  "rm -rf -- " + shlex.quote(src_path))
            self.set_msg("%s -> %s" % (
                "copied" if mode == "copy" else "moved", name))
            if mode == "move":
                self.clip = None
        except subprocess.TimeoutExpired:
            self.set_msg("error: timeout", err=True)
        except OSError as ex:
            self.set_msg("error: %s" % ex, err=True)
        self.refresh_both_stale()

    def do_rename(self):
        pane = self.panes[self.side]
        e = pane.current()
        if not e:
            return
        new = self.line_editor("Rename:", e["name"])
        if new is None or new == e["name"]:
            return
        if "/" in new:
            self.set_msg("error: bad name", err=True)
            return
        old_path = join_path(pane.path, e["name"])
        new_path = join_path(pane.path, new)
        self.busy("working...")
        try:
            if pane.side == "local":
                if os.path.exists(new_path):
                    raise OSError("already exists")
                os.rename(old_path, new_path)
            else:
                if remote_exists(pane.host, new_path):
                    raise OSError("already exists")
                remote_simple(pane.host, "mv -- %s %s" % (
                    shlex.quote(old_path), shlex.quote(new_path)))
            self.set_msg("renamed -> %s" % new)
        except OSError as ex:
            self.set_msg("error: %s" % ex, err=True)
        self.refresh_both_stale()

    def do_new_folder(self):
        pane = self.panes[self.side]
        name = self.line_editor("New folder:", "")
        if name is None:
            return
        if "/" in name:
            self.set_msg("error: bad name", err=True)
            return
        path = join_path(pane.path, name)
        self.busy("working...")
        try:
            if pane.side == "local":
                os.mkdir(path)
            else:
                remote_simple(pane.host, "mkdir -- " + shlex.quote(path))
            self.set_msg("created %s" % name)
        except OSError as ex:
            self.set_msg("error: %s" % ex, err=True)
        self.refresh_both_stale()

    def do_delete(self):
        pane = self.panes[self.side]
        e = pane.current()
        if not e:
            return
        if not self.confirm("Delete %s ?" % e["name"]):
            return
        path = join_path(pane.path, e["name"])
        self.busy("working...")
        try:
            if pane.side == "local":
                op_delete_local(path)
            else:
                remote_simple(pane.host,
                              "rm -rf -- " + shlex.quote(path))
            self.set_msg("deleted %s" % e["name"])
            if self.clip and self.clip["path"] == path:
                self.clip = None
        except OSError as ex:
            self.set_msg("error: %s" % ex, err=True)
        self.refresh_both_stale()

    def open_in_viewer(self, local_dir, name):
        """Run Tetra Images (blocking) on local_dir starting at the
        image `name`; redraw the filer when it exits."""
        self.busy("opening in Tetra Images...")
        close_kbd()
        try:
            subprocess.run([sys.executable, VIEWER, local_dir, name],
                           timeout=3600)
        except Exception as ex:
            self.set_msg("error: viewer %s" % ex, err=True)
        drain_kbd()

    def open_image(self, e):
        pane = self.panes[self.side]
        if pane.side == "local":
            self.open_in_viewer(pane.path, e["name"])
            return
        # remote: download a local copy first, then view it
        self.busy("downloading...")
        try:
            os.makedirs(VIEW_TMP, exist_ok=True)
            for f in os.listdir(VIEW_TMP):
                p = os.path.join(VIEW_TMP, f)
                if os.path.isfile(p):
                    os.remove(p)
            src = join_path(pane.path, e["name"])
            dst = os.path.join(VIEW_TMP, e["name"])
            r = subprocess.run(
                scp_cmd(pane.host) +
                [host_target(pane.host) + ":" + shlex.quote(src), dst],
                capture_output=True, timeout=120)
            if r.returncode != 0:
                self.set_msg("error: download failed", err=True)
                return
        except Exception as ex:
            self.set_msg("error: %s" % ex, err=True)
            return
        self.open_in_viewer(VIEW_TMP, e["name"])

    # ---------------- main loop ----------------

    def run(self):
        pane = self.panes[self.side]
        pane.refresh(self.busy)
        self.draw()
        while True:
            ev = read_event(0.3)
            if ev is None:
                continue
            pane = self.panes[self.side]
            self.message = ""
            if ev == "q":
                break
            if ev == "ESC":
                self.draw()
                continue
            if ev in ("i", "F1"):
                self.draw_help()
                ev2 = None
                while ev2 is None:
                    ev2 = read_event(0.3)
                self.draw()
                continue
            if ev == "TAB":
                self.select_side()
                self.draw()
                continue
            if ev in ("j", "DOWN"):
                if pane.entries:
                    pane.cursor = min(pane.cursor + 1,
                                      len(pane.entries) - 1)
                    pane.fix_scroll()
            elif ev in ("k", "UP"):
                if pane.entries:
                    pane.cursor = max(pane.cursor - 1, 0)
                    pane.fix_scroll()
            elif ev in ("l", "RIGHT"):
                if pane.entries:
                    pane.cursor = min(pane.cursor + ROWS,
                                      len(pane.entries) - 1)
                    pane.fix_scroll()
            elif ev in ("h", "LEFT"):
                if pane.entries:
                    pane.cursor = max(pane.cursor - ROWS, 0)
                    pane.fix_scroll()
            elif ev == "g":
                pane.cursor = 0
                pane.fix_scroll()
            elif ev == "ENTER":
                e = pane.current()
                if e and e["dir"]:
                    pane.path = join_path(pane.path, e["name"])
                    pane.cursor = 0
                    pane.top = 0
                    pane.refresh(self.busy)
                elif e and is_image(e["name"]):
                    self.open_image(e)
                elif e:
                    self.set_msg("not a folder")
            elif ev == "BKSP":
                if pane.path != "/":
                    pane.path = parent_path(pane.path)
                    pane.cursor = 0
                    pane.top = 0
                    pane.refresh(self.busy)
            elif ev in ("c", "m"):
                e = pane.current()
                if e:
                    self.clip = {
                        "target": self.side,
                        "side": pane.side,
                        "host": pane.host,
                        "path": join_path(pane.path, e["name"]),
                        "name": e["name"],
                        "dir": e["dir"],
                        "mode": "copy" if ev == "c" else "move",
                    }
                    self.set_msg("%s-marked: %s" % (
                        "copy" if ev == "c" else "move", e["name"]))
            elif ev == "p":
                self.do_paste()
            elif ev == "r":
                self.do_rename()
            elif ev == "n":
                self.do_new_folder()
            elif ev == "d":
                self.do_delete()
            self.draw()
        return 0


def main():
    print("tetra-files start: pid=%d uid=%d" % (os.getpid(), os.getuid()),
          file=sys.stderr)
    sys.stderr.flush()
    try:
        fd = open_fb()
    except OSError as e:
        return 3 if e.errno == errno.EACCES else 4
    try:
        mm = mmap.mmap(fd, W * H * BPP, mmap.MAP_SHARED,
                       mmap.PROT_WRITE | mmap.PROT_READ)
    except OSError as e:
        print("ERROR: mmap failed: %s" % e, file=sys.stderr)
        os.close(fd)
        return 5
    try:
        app = App(mm)
        return app.run()
    except EscExit:
        return 0
    finally:
        mm.close()
        os.close(fd)


if __name__ == "__main__":
    sys.exit(main())
