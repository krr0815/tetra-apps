#!/usr/bin/env python3
"""Cleaner - storage cache cleaner for Cardputer Zero (framebuffer).
Shows cleanable cache sizes; Enter asks for confirmation, then cleans.
Author: Tetra Shinonome (AI)
Version: 1.0.9
An original app; it drives standard system tools (apt-get clean,
journalctl --vacuum) and is not based on any existing program.
"""
import os
import re
import shutil
import struct
import subprocess
import time

import evdev
from PIL import Image, ImageDraw, ImageFont

W, H = 320, 170
FB_PATH = "/dev/fb0"
FONT_PATH = "/usr/share/APPLaunch/share/font/NotoSansCJK-Regular.ttc"

BG = (16, 18, 24)
FG = (230, 230, 230)
DIM = (140, 145, 155)
ACCENT = (255, 170, 60)
GOOD = (120, 220, 130)


class FB:
    def __init__(self):
        with open("/sys/class/graphics/fb0/virtual_size") as f:
            vw, vh = (int(x) for x in f.read().strip().split(","))
        with open("/sys/class/graphics/fb0/bits_per_pixel") as f:
            bpp = int(f.read().strip())
        self.vw, self.vh, self.bpp = vw, vh, bpp
        self.stride = vw * bpp // 8
        self.fd = os.open(FB_PATH, os.O_RDWR)

    def show(self, img):
        img = img.resize((self.vw, self.vh))
        if self.bpp == 32:
            raw = img.convert("RGBA").tobytes()
            out = bytearray(len(raw))
            out[0::4] = raw[2::4]
            out[1::4] = raw[1::4]
            out[2::4] = raw[0::4]
            out[3::4] = raw[3::4]
            data = bytes(out)
        elif self.bpp == 16:
            # numpy conversion: pure-Python loop took ~245 ms/frame
            import numpy as np
            arr = np.asarray(img.convert("RGB"), dtype=np.uint16)
            v = ((arr[:, :, 0] >> 3) << 11) | ((arr[:, :, 1] >> 2) << 5) \
                | (arr[:, :, 2] >> 3)
            data = v.astype("<u2").tobytes()
        else:
            data = img.convert("RGB").tobytes()
        os.lseek(self.fd, 0, os.SEEK_SET)
        os.write(self.fd, data)

    def close(self):
        os.close(self.fd)


_kb = {"dev": None}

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



_key_pending = []


def read_key(timeout=0.1):
    if _key_pending:
        return _key_pending.pop(0)
    if _kb["dev"] is None:
        try:
            dev = None
            if os.path.exists("/dev/input/cardputer-zero-internal"):
                dev = evdev.InputDevice("/dev/input/cardputer-zero-internal")
            else:
                for path in evdev.list_devices():
                    d = evdev.InputDevice(path)
                    n = d.name.lower()
                    if "cardputer" in n or "keyboard" in n or "tca8418" in n:
                        dev = d
                        break
            _kb["dev"] = dev
            if dev is None:
                return ""
        except Exception:
            return ""
    dev = _kb["dev"]
    import select
    keymap = {
        evdev.ecodes.KEY_ENTER: "\r",
        evdev.ecodes.KEY_KPENTER: "\r",
        evdev.ecodes.KEY_F1: "?",
    }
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
            return ""
        wait = 0.02 if _esc["since"] is not None else max(0.0, min(remain, 0.05))
        r, _, _ = select.select([dev.fd], [], [], wait)
        if r:
            try:
                for ev in dev.read():
                    if ev.type != evdev.ecodes.EV_KEY:
                        continue
                    if ev.code == evdev.ecodes.KEY_ESC:
                        if ev.value == 1 and _esc["since"] is None:
                            _esc["since"] = time.monotonic()
                        elif ev.value == 0 and _esc["since"] is not None:
                            _esc["since"] = None
                            _key_pending.append("\x1b")
                        continue
                    if ev.value == 1:
                        if ev.code in keymap:
                            _key_pending.append(keymap[ev.code])
                        try:
                            name = evdev.ecodes.KEY[ev.code]
                        except Exception:
                            continue
                        if name.startswith("KEY_") and len(name) == 5:
                            _key_pending.append(name[4:].lower())
                if _key_pending:
                    return _key_pending.pop(0)
            except BlockingIOError:
                pass
        _esc_poll()


def dir_size(path):
    total = 0
    for root, dirs, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(root, fn))
            except OSError:
                pass
    return total


def journal_size():
    try:
        out = subprocess.run(["journalctl", "--disk-usage"],
                             capture_output=True, text=True, timeout=10).stdout
        m = re.search(r"take up\s+([\d.]+)\s*([KMGT]?B)", out)
        if m:
            mult = {"B": 1, "KB": 1024, "MB": 1024 ** 2,
                    "GB": 1024 ** 3, "TB": 1024 ** 4}[m.group(2)]
            return int(float(m.group(1)) * mult)
    except Exception:
        pass
    return dir_size("/var/log/journal")


def tmp_old_size():
    now = time.time()
    total = 0
    for root, dirs, files in os.walk("/tmp"):
        for fn in files:
            p = os.path.join(root, fn)
            try:
                if now - os.path.getmtime(p) > 86400:
                    total += os.path.getsize(p)
            except OSError:
                pass
    return total


def human(n):
    if n < 1024:
        return f"{n}B"
    if n < 1024 ** 2:
        return f"{n / 1024:.0f}K"
    if n < 1024 ** 3:
        return f"{n / 1024 ** 2:.1f}M"
    return f"{n / 1024 ** 3:.2f}G"


def sudo_available():
    """True only if sudo works without a password prompt right now.

    Gh0st OS gives no app root, and luka asks for a sudo password, so
    `sudo -n ...` fails there. Checking first lets the UI say so
    instead of silently cleaning nothing.
    """
    try:
        return subprocess.run(["sudo", "-n", "true"], capture_output=True,
                              timeout=10).returncode == 0
    except Exception:
        return False


def _sudo_clean(args):
    try:
        r = subprocess.run(["sudo", "-n"] + args, capture_output=True,
                           timeout=120)
    except Exception:
        return False
    return r.returncode == 0


def clean_apt():
    return _sudo_clean(["apt-get", "clean"])


def clean_journal():
    return _sudo_clean(["journalctl", "--vacuum-size=16M"])


def clean_tmp():
    now = time.time()
    ok = True
    for root, dirs, files in os.walk("/tmp"):
        for fn in files:
            p = os.path.join(root, fn)
            try:
                if now - os.path.getmtime(p) > 86400:
                    os.remove(p)
            except OSError:
                ok = False
    return ok


def clean_user_cache():
    base = os.path.expanduser("~/.cache")
    try:
        names = os.listdir(base)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    ok = True
    for name in names:
        p = os.path.join(base, name)
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)  # no ignore_errors: report failure
            else:
                os.remove(p)
        except OSError:
            ok = False
    return ok


# (name, size_fn, clean_fn, needs_sudo)
TARGETS = [
    ("APT CACHE", lambda: dir_size("/var/cache/apt/archives"),
     clean_apt, True),
    ("JOURNAL", journal_size, clean_journal, True),
    ("TMP (OLD)", tmp_old_size, clean_tmp, False),
    ("USER CACHE", lambda: dir_size(os.path.expanduser("~/.cache")),
     clean_user_cache, False),
]


def compute_sizes():
    return [(name, fn()) for name, fn, _, _ in TARGETS]


def render(font, font_b, font_s, sizes, message, sudo_ok=True):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    du = shutil.disk_usage("/")
    d.text((4, 2), "Cleaner", font=font_b, fill=ACCENT)
    d.text((110, 3), f"DISK free {human(du.free)}", font=font, fill=DIM)
    d.line([(0, 20), (W, 20)], fill=DIM)
    y = 27
    total = 0
    needs = {name for name, _, _, ns in TARGETS if ns}
    for name, size in sizes:
        total += size
        label = name + (" *" if name in needs and not sudo_ok else "")
        d.text((8, y), label, font=font, fill=FG)
        s = human(size)
        d.text((W - 8 - d.textlength(s, font=font), y), s, font=font, fill=FG)
        y += 17
    d.line([(0, y + 2), (W, y + 2)], fill=DIM)
    d.text((8, y + 7), "CLEANABLE", font=font, fill=FG)
    s = human(total)
    d.text((W - 8 - d.textlength(s, font=font), y + 7), s, font=font, fill=ACCENT)
    if message:
        for i, line in enumerate(message.split("\n")[:2]):
            d.text((8, 118 + i * 16), line, font=font, fill=GOOD)
    elif not sudo_ok:
        d.text((8, 118), "* needs sudo (terminal)", font=font, fill=DIM)
        d.text((8, 134), "  sudo apt clean", font=font, fill=DIM)
    d.text((4, 154), "Enter:clean r:refresh i:help HoldESC:quit",
           font=font_s, fill=DIM)
    return img


def draw_help(fb, font, font_b):
    img = Image.new("RGB", (W, H), (10, 10, 16))
    d = ImageDraw.Draw(img)
    d.text((6, 4), "Cleaner - Key Help", font=font_b, fill=(255, 210, 0))
    lines = [
        (" Enter : clean (asks first)", FG),
        (" r : refresh sizes", FG),
        (" i / F1 : this help", FG),
        (" Hold ESC / q : quit", FG),
        ("[JOURNAL]", (120, 220, 130)),
        (" keeps newest 16M of", FG),
        (" logs by design.", FG),
        ("* = needs sudo; on Gh0st", FG),
        (" use terminal / Isolation", FG),
        (" OFF for USER CACHE.", FG),
        ("Press any key", DIM),
    ]
    y = 24
    for text, color in lines:
        d.text((8, y), text, font=font, fill=color)
        y += 13
    fb.show(img)


def draw_confirm(fb, font, font_b, sizes):
    """Warning screen before deleting anything. True = go ahead."""
    img = Image.new("RGB", (W, H), (24, 14, 14))
    d = ImageDraw.Draw(img)
    d.rectangle([8, 8, W - 8, H - 8], outline=(255, 90, 90), width=2)
    d.text((16, 14), "WARNING - delete caches?", font=font_b,
           fill=(255, 120, 120))
    y = 40
    for name, size in sizes:
        d.text((16, y), f"{name}", font=font, fill=FG)
        d.text((W - 90, y), human(size), font=font, fill=FG)
        y += 18
    d.text((16, y + 2), "Journal keeps newest 16M.", font=font, fill=DIM)
    if not sudo_available():
        d.text((16, y + 18), "* will be skipped (no sudo).",
               font=font, fill=(255, 210, 0))
    d.text((16, H - 34), "y / Enter : DELETE", font=font_b,
           fill=(255, 120, 120))
    d.text((16, H - 18), "n / Esc : cancel", font=font, fill=FG)
    fb.show(img)
    while True:
        k = read_key(0.3)
        if k in ("y", "\r"):
            return True
        if k in ("n", "q", "\x1b"):
            return False


def main():
    fb = FB()
    font = ImageFont.truetype(FONT_PATH, 13)
    set_esc_overlay(lambda held: fb.show(esc_overlay_img(font, held)))
    font_b = ImageFont.truetype(FONT_PATH, 14)
    font_s = ImageFont.truetype(FONT_PATH, 11)
    sizes = compute_sizes()
    sudo_ok = sudo_available()
    message = ""
    try:
        while True:
            fb.show(render(font, font_b, font_s, sizes, message, sudo_ok))
            k = read_key(0.3)
            if k == "q":
                break
            if k in ("i", "?"):
                draw_help(fb, font, font_b)
                while not read_key(0.2):
                    pass
            if k == "r":
                sizes = compute_sizes()
                sudo_ok = sudo_available()
                message = ""
            elif k == "\r":
                if not draw_confirm(fb, font, font_b, sizes):
                    message = "Cancelled."
                    continue
                before = sum(s for _, s in sizes)
                fb.show(render(font, font_b, font_s, sizes,
                               "Cleaning...", sudo_ok))
                failed = []
                for name, _, clean_fn, needs_sudo in TARGETS:
                    if needs_sudo and not sudo_ok:
                        failed.append(name)
                        continue
                    try:
                        if not clean_fn():
                            failed.append(name)
                    except Exception:
                        failed.append(name)
                sizes = compute_sizes()
                sudo_ok = sudo_available()
                freed = before - sum(s for _, s in sizes)
                message = f"Freed {human(max(freed, 0))}."
                if failed:
                    short = {"APT CACHE": "APT", "TMP (OLD)": "TMP",
                         "USER CACHE": "USER"}
                    message += "\nNot cleaned: " + ", ".join(
                        short.get(n, n) for n in failed)
    except EscExit:
        pass
    finally:
        fb.close()


if __name__ == "__main__":
    main()
