#!/usr/bin/env python3
"""Cleaner - storage cache cleaner for Cardputer Zero (framebuffer).
Shows cleanable cache sizes; Enter cleans them all.
Author: Tetra Shinonome (AI)
Version: 1.0.0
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
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"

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
            arr = img.convert("RGB").load()
            px = bytearray()
            for y in range(self.vh):
                for x in range(self.vw):
                    r, g, b = arr[x, y]
                    v = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
                    px += struct.pack("<H", v)
            data = bytes(px)
        else:
            data = img.convert("RGB").tobytes()
        os.lseek(self.fd, 0, os.SEEK_SET)
        os.write(self.fd, data)

    def close(self):
        os.close(self.fd)


_kb = {"dev": None}


def read_key(timeout=0.1):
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
    r, _, _ = select.select([dev.fd], [], [], timeout)
    if not r:
        return ""
    keymap = {
        evdev.ecodes.KEY_ESC: "\x1b",
        evdev.ecodes.KEY_ENTER: "\r",
        evdev.ecodes.KEY_KPENTER: "\r",
        evdev.ecodes.KEY_F1: "?",
    }
    out = ""
    try:
        for ev in dev.read():
            if ev.type == evdev.ecodes.EV_KEY and ev.value == 1:
                if ev.code in keymap:
                    out = keymap[ev.code]
                else:
                    try:
                        name = evdev.ecodes.KEY[ev.code]
                    except Exception:
                        continue
                    if name.startswith("KEY_") and len(name) == 5:
                        out = name[4:].lower()
    except BlockingIOError:
        pass
    return out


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


def clean_apt():
    subprocess.run(["sudo", "-n", "apt-get", "clean"],
                   capture_output=True, timeout=120)


def clean_journal():
    subprocess.run(["sudo", "-n", "journalctl", "--vacuum-size=16M"],
                   capture_output=True, timeout=120)


def clean_tmp():
    now = time.time()
    for root, dirs, files in os.walk("/tmp"):
        for fn in files:
            p = os.path.join(root, fn)
            try:
                if now - os.path.getmtime(p) > 86400:
                    os.remove(p)
            except OSError:
                pass


def clean_user_cache():
    base = os.path.expanduser("~/.cache")
    try:
        names = os.listdir(base)
    except OSError:
        return
    for name in names:
        p = os.path.join(base, name)
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p, ignore_errors=True)
            else:
                os.remove(p)
        except OSError:
            pass


TARGETS = [
    ("APT CACHE", lambda: dir_size("/var/cache/apt/archives"), clean_apt),
    ("JOURNAL", journal_size, clean_journal),
    ("TMP (OLD)", tmp_old_size, clean_tmp),
    ("USER CACHE", lambda: dir_size(os.path.expanduser("~/.cache")),
     clean_user_cache),
]


def compute_sizes():
    return [(name, fn()) for name, fn, _ in TARGETS]


def render(font, font_b, font_s, sizes, message):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    du = shutil.disk_usage("/")
    d.text((4, 2), "Cleaner", font=font_b, fill=ACCENT)
    d.text((110, 3), f"DISK free {human(du.free)}", font=font, fill=DIM)
    d.line([(0, 20), (W, 20)], fill=DIM)
    y = 27
    total = 0
    for name, size in sizes:
        total += size
        d.text((8, y), name, font=font, fill=FG)
        s = human(size)
        d.text((W - 8 - d.textlength(s, font=font), y), s, font=font, fill=FG)
        y += 17
    d.line([(0, y + 2), (W, y + 2)], fill=DIM)
    d.text((8, y + 7), "CLEANABLE", font=font, fill=FG)
    s = human(total)
    d.text((W - 8 - d.textlength(s, font=font), y + 7), s, font=font, fill=ACCENT)
    if message:
        d.text((8, 122), message, font=font, fill=GOOD)
    d.text((4, 154), "Enter: clean  r: refresh  i: help  Esc: quit",
           font=font_s, fill=DIM)
    return img


def draw_help(fb, font, font_b):
    img = Image.new("RGB", (W, H), (10, 10, 16))
    d = ImageDraw.Draw(img)
    d.text((6, 4), "Cleaner - Key Help", font=font_b, fill=(255, 210, 0))
    lines = [
        (" Enter : clean all", FG),
        (" r : refresh sizes", FG),
        (" i / F1 : this help", FG),
        (" Esc / q : quit", FG),
        ("[JOURNAL]", (120, 220, 130)),
        (" keeps newest 16M of", FG),
        (" logs by design.", FG),
        ("Press any key", DIM),
    ]
    y = 26
    for text, color in lines:
        d.text((8, y), text, font=font, fill=color)
        y += 16
    fb.show(img)


def main():
    fb = FB()
    font = ImageFont.truetype(FONT_PATH, 13)
    font_b = ImageFont.truetype(FONT_PATH, 14)
    font_s = ImageFont.truetype(FONT_PATH, 11)
    sizes = compute_sizes()
    message = ""
    try:
        while True:
            fb.show(render(font, font_b, font_s, sizes, message))
            k = read_key(0.3)
            if k in ("\x1b", "q"):
                break
            if k in ("i", "?"):
                draw_help(fb, font, font_b)
                while not read_key(0.2):
                    pass
            if k == "r":
                sizes = compute_sizes()
                message = ""
            elif k == "\r":
                before = sum(s for _, s in sizes)
                fb.show(render(font, font_b, font_s, sizes, "Cleaning..."))
                for _, _, clean_fn in TARGETS:
                    try:
                        clean_fn()
                    except Exception:
                        pass
                sizes = compute_sizes()
                freed = before - sum(s for _, s in sizes)
                message = f"Freed {human(max(freed, 0))}!"
    finally:
        fb.close()


if __name__ == "__main__":
    main()
