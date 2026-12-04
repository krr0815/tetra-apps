#!/usr/bin/env python3
"""Tetra Images: browse JPG/PNG from a directory on /dev/fb0.

Based on Demo_ImageViewer from CardputerZero/AppBuilder (MIT License),
extended by Tetra Shinonome (AI): evdev keyboard input, thumbnail grid with
paging, zoom/pan, lockscreen set/restore, key help.
Version: 1.1.0 (based on Demo_ImageViewer / demo-imgview 0.1)

Usage: viewer.py <dir> [start_name]
With start_name (a file name inside <dir>), start directly in full
view at that image; otherwise start with the thumbnail grid.
Keys: hjkl/arrows move, Enter open, +/- zoom, s lockscreen, i help.
"""

import errno
import grp
import mmap
import os
import select
import subprocess
import sys
import time

from PIL import Image, ImageDraw, ImageFont

FB_DEV = "/dev/fb0"
W, H = 320, 170
BPP = 2
EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".gif")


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


def list_images(d):
    try:
        files = sorted(f for f in os.listdir(d) if f.lower().endswith(EXTS))
    except OSError:
        files = []
    return [os.path.join(d, f) for f in files]


def load_and_fit(path):
    canvas = Image.new("RGB", (W, H), (0, 0, 0))
    try:
        im = Image.open(path).convert("RGB")
    except OSError:
        return canvas
    im.thumbnail((W, H), Image.LANCZOS)
    x = (W - im.width) // 2
    y = (H - im.height) // 2
    canvas.paste(im, (x, y))
    return canvas


def banner_image(lines):
    canvas = Image.new("RGB", (W, H), (0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.load_default()
    except OSError:
        font = None
    y = 20
    for line in lines:
        draw.text((10, y), line, fill=(255, 255, 255), font=font)
        y += 16
    return canvas


_kbd_dev = None


def _open_kbd():
    global _kbd_dev
    if _kbd_dev is not None:
        return _kbd_dev
    import evdev
    path = "/dev/input/cardputer-zero-internal"
    if not os.path.exists(path):
        for cand in evdev.list_devices():
            d = evdev.InputDevice(cand)
            nm = d.name.lower()
            if "keyboard" in nm or "cardputer" in nm:
                path = cand
                break
            d.close()
    _kbd_dev = evdev.InputDevice(path)
    return _kbd_dev


def read_key():
    # Patched by Tetra: read the physical keyboard via evdev instead of
    # stdin (APPLaunch has no TTY, so stdin never delivers key presses).
    try:
        dev = _open_kbd()
    except Exception:
        return ""
    import evdev
    dr, _, _ = select.select([dev.fd], [], [], 0.2)
    if not dr:
        return ""
    keymap = {
        evdev.ecodes.KEY_L: "l", evdev.ecodes.KEY_D: "d",
        evdev.ecodes.KEY_N: "n", evdev.ecodes.KEY_RIGHT: "l",
        evdev.ecodes.KEY_H: "h", evdev.ecodes.KEY_A: "a",
        evdev.ecodes.KEY_P: "p", evdev.ecodes.KEY_LEFT: "h",
        evdev.ecodes.KEY_ESC: "\x1b",
        evdev.ecodes.KEY_ENTER: "\n", evdev.ecodes.KEY_KPENTER: "\n",
        evdev.ecodes.KEY_J: "j", evdev.ecodes.KEY_DOWN: "j",
        evdev.ecodes.KEY_K: "k", evdev.ecodes.KEY_UP: "k",
        evdev.ecodes.KEY_EQUAL: "+", evdev.ecodes.KEY_KPPLUS: "+",
        evdev.ecodes.KEY_MINUS: "-", evdev.ecodes.KEY_KPMINUS: "-",
        evdev.ecodes.KEY_0: "0",
        evdev.ecodes.KEY_S: "s", evdev.ecodes.KEY_D: "d",
        evdev.ecodes.KEY_I: "?", evdev.ecodes.KEY_F1: "?",
    }
    try:
        for ev in dev.read():
            if ev.type == evdev.ecodes.EV_KEY and ev.value == 1 and ev.code in keymap:
                return keymap[ev.code]
    except OSError:
        return ""
    return ""


def groups_of(user):
    try:
        return [g.gr_name for g in grp.getgrall() if user in g.gr_mem]
    except OSError:
        return []


def open_fb():
    """Open /dev/fb0 O_RDWR; return fd or raise with a clear message."""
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
        gs = groups_of(user)
        print(
            "ERROR: EACCES opening %s as user=%s (uid=%d). "
            "Groups for this user: %s. "
            "Need membership in 'video'. If just added via usermod, the "
            "session must be restarted (systemctl restart APPLaunch.service). "
            "NOT re-introducing sudo -- see packaging/README." % (
                FB_DEV, user, os.getuid(), ",".join(gs) or "(none)"),
            file=sys.stderr,
        )
        raise
    except FileNotFoundError:
        print("ERROR: %s does not exist. Is the fbcon driver loaded?" % FB_DEV,
              file=sys.stderr)
        raise
    except OSError as e:
        print("ERROR: open(%s) failed: errno=%d %s" % (
            FB_DEV, e.errno or 0, os.strerror(e.errno or 0)), file=sys.stderr)
        raise


def main():
    # Startup banner (diagnostic; captured by wrapper's log redirect).
    print(
        "demo-imgview start: pid=%d uid=%d gid=%d argv=%r" % (
            os.getpid(), os.getuid(), os.getgid(), sys.argv),
        file=sys.stderr,
    )
    sys.stderr.flush()

    if len(sys.argv) < 2:
        print("usage: viewer.py <dir>", file=sys.stderr)
        return 2

    d = sys.argv[1]
    start_name = sys.argv[2] if len(sys.argv) > 2 else None
    files = list_images(d)
    missing = not os.path.isdir(d)
    print("demo-imgview: dir=%s missing=%s count=%d" % (d, missing, len(files)),
          file=sys.stderr)
    sys.stderr.flush()

    try:
        fd = open_fb()
    except OSError as e:
        # Already logged a clear message above.
        return 3 if e.errno == errno.EACCES else 4

    try:
        mm = mmap.mmap(fd, W * H * BPP, mmap.MAP_SHARED,
                       mmap.PROT_WRITE | mmap.PROT_READ)
    except OSError as e:
        print("ERROR: mmap(%s) failed: %s" % (FB_DEV, e), file=sys.stderr)
        os.close(fd)
        return 5

    try:
        if not files:
            # Draw a "no images" banner and wait for ESC.
            msg = "No images found" if not missing else "Missing samples dir"
            img = banner_image([
                msg,
                d if len(d) < 40 else "..." + d[-37:],
                "Press ESC to quit",
            ])
            mm.seek(0)
            mm.write(image_to_rgb565(img))
            while True:
                k = read_key()
                if k == "\x1b":
                    break
            return 0

        COLS = 3
        CW, CH = W // COLS, H // 2
        _thumbs = {}

        def get_thumb(path):
            if path not in _thumbs:
                try:
                    im = Image.open(path).convert("RGB")
                except OSError:
                    im = Image.new("RGB", (CW - 6, CH - 18), (40, 40, 40))
                im.thumbnail((CW - 6, CH - 18), Image.LANCZOS)
                _thumbs[path] = im
            return _thumbs[path]

        def draw_grid(sel):
            canvas = Image.new("RGB", (W, H), (0, 0, 0))
            draw = ImageDraw.Draw(canvas)
            try:
                font = ImageFont.load_default()
            except OSError:
                font = None
            base = (sel // (COLS * 2)) * (COLS * 2)
            for j, path in enumerate(files[base:base + COLS * 2]):
                i = base + j
                cx = (j % COLS) * CW
                cy = (j // COLS) * CH
                th = get_thumb(path)
                canvas.paste(th, (cx + (CW - th.width) // 2, cy + 3))
                name = os.path.basename(path)
                if len(name) > 15:
                    name = name[:14] + "~"
                draw.text((cx + 4, cy + CH - 13), name,
                          fill=(200, 200, 200), font=font)
                if i == sel:
                    draw.rectangle([cx + 1, cy + 1, cx + CW - 2, cy + CH - 2],
                                   outline=(255, 210, 0), width=2)
            mm.seek(0)
            mm.write(image_to_rgb565(canvas))

        ZOOMS = [1.0, 1.5, 2.0, 3.0, 4.0]
        view = {"zi": 0, "pan": [0.5, 0.5]}
        holder = {"canvas": None}
        LOCK = "/usr/share/APPLaunch/share/images/lockscreen.png"

        def reset_view():
            view["zi"] = 0
            view["pan"] = [0.5, 0.5]

        def set_lockscreen():
            canvas = holder.get("canvas")
            if canvas is None:
                return False
            crop = canvas.crop((0, 10, W, 160))
            tmp = "/tmp/viewer_lock.png"
            try:
                crop.save(tmp)
                subprocess.run(["sudo", "-n", "cp", LOCK, LOCK + ".prev"],
                               capture_output=True, timeout=15)
                r = subprocess.run(["sudo", "-n", "cp", tmp, LOCK],
                                   capture_output=True, timeout=15)
                return r.returncode == 0
            except Exception:
                return False

        def restore_default_lock():
            try:
                r = subprocess.run(["sudo", "-n", "cp", LOCK + ".orig", LOCK],
                                   capture_output=True, timeout=15)
                return r.returncode == 0
            except Exception:
                return False

        def show_msg(text):
            img = banner_image([text])
            mm.seek(0)
            mm.write(image_to_rgb565(img))
            time.sleep(0.9)

        def draw_help():
            canvas = Image.new("RGB", (W, H), (10, 10, 16))
            draw = ImageDraw.Draw(canvas)
            try:
                font = ImageFont.load_default()
            except OSError:
                font = None
            lines = [
                ("Images - Key Help", (255, 210, 0)),
                ("[Grid]", (120, 220, 130)),
                (" hjkl / arrows : move", (220, 220, 220)),
                (" Enter : open    Esc : quit", (220, 220, 220)),
                ("[Full view]", (120, 220, 130)),
                (" + / - : zoom    0 : reset", (220, 220, 220)),
                (" hjkl : pan / prev-next", (220, 220, 220)),
                (" s : set lockscreen", (220, 220, 220)),
                (" d : default lockscreen", (220, 220, 220)),
                (" Esc / Enter : back", (220, 220, 220)),
                ("Press any key", (140, 140, 140)),
            ]
            y = 5
            for text, color in lines:
                draw.text((8, y), text, fill=color, font=font)
                y += 15
            mm.seek(0)
            mm.write(image_to_rgb565(canvas))

        def draw_full(i):
            canvas = Image.new("RGB", (W, H), (0, 0, 0))
            try:
                im = Image.open(files[i]).convert("RGB")
            except OSError:
                im = None
            if im is not None:
                if max(im.size) > 1280:
                    im.thumbnail((1280, 1280), Image.LANCZOS)
                fit = im.copy()
                fit.thumbnail((W, H), Image.LANCZOS)
                z = ZOOMS[view["zi"]]
                if z == 1.0:
                    canvas.paste(fit, ((W - fit.width) // 2,
                                       (H - fit.height) // 2))
                else:
                    zw = max(1, int(fit.width * z))
                    zh = max(1, int(fit.height * z))
                    big = fit.resize((zw, zh), Image.LANCZOS)
                    cx = int(view["pan"][0] * zw)
                    cy = int(view["pan"][1] * zh)
                    x0 = min(max(cx - W // 2, 0), max(zw - W, 0))
                    y0 = min(max(cy - H // 2, 0), max(zh - H, 0))
                    canvas.paste(big.crop((x0, y0, x0 + W, y0 + H)), (0, 0))
                    draw = ImageDraw.Draw(canvas)
                    label = "x%g" % z
                    draw.rectangle([W - 36, 1, W - 1, 13], fill=(0, 0, 0))
                    draw.text((W - 32, 2), label, fill=(255, 210, 0))
            holder["canvas"] = canvas
            mm.seek(0)
            mm.write(image_to_rgb565(canvas))

        idx = 0
        mode = "grid"
        if start_name:
            names = [os.path.basename(p) for p in files]
            if start_name in names:
                idx = names.index(start_name)
                mode = "full"
                reset_view()
                draw_full(idx)
            else:
                draw_grid(idx)
        else:
            draw_grid(idx)
        while True:
            k = ""
            while not k:
                k = read_key()
            if k == "?":
                draw_help()
                k2 = ""
                while not k2:
                    k2 = read_key()
                if mode == "grid":
                    draw_grid(idx)
                else:
                    draw_full(idx)
                continue
            if mode == "grid":
                if k == "\x1b":
                    break
                if k in ("n", "l", "d"):
                    idx = (idx + 1) % len(files)
                elif k in ("p", "h", "a"):
                    idx = (idx - 1) % len(files)
                elif k == "j":
                    idx = (idx + COLS) % len(files)
                elif k == "k":
                    idx = (idx - COLS) % len(files)
                elif k == "\n":
                    mode = "full"
                    reset_view()
                    draw_full(idx)
                    continue
                draw_grid(idx)
            else:
                if k == "\x1b" or k == "\n":
                    mode = "grid"
                    reset_view()
                    draw_grid(idx)
                elif k == "+":
                    view["zi"] = min(view["zi"] + 1, len(ZOOMS) - 1)
                    draw_full(idx)
                elif k == "-":
                    view["zi"] = max(view["zi"] - 1, 0)
                    if view["zi"] == 0:
                        view["pan"] = [0.5, 0.5]
                    draw_full(idx)
                elif k == "0":
                    reset_view()
                    draw_full(idx)
                elif k == "s":
                    ok = set_lockscreen()
                    show_msg("Lockscreen set!" if ok else "Set failed")
                    draw_full(idx)
                elif k == "d":
                    ok = restore_default_lock()
                    show_msg("Restored default" if ok else "Restore failed")
                    draw_full(idx)
                elif view["zi"] > 0 and k in ("h", "a", "l", "d", "j", "k"):
                    step = 0.5 / ZOOMS[view["zi"]]
                    if k in ("h", "a"):
                        view["pan"][0] -= step
                    elif k in ("l", "d"):
                        view["pan"][0] += step
                    elif k == "k":
                        view["pan"][1] -= step
                    elif k == "j":
                        view["pan"][1] += step
                    view["pan"][0] = min(max(view["pan"][0], 0.0), 1.0)
                    view["pan"][1] = min(max(view["pan"][1], 0.0), 1.0)
                    draw_full(idx)
                elif k in ("n", "l", "d"):
                    idx = (idx + 1) % len(files)
                    reset_view()
                    draw_full(idx)
                elif k in ("p", "h", "a"):
                    idx = (idx - 1) % len(files)
                    reset_view()
                    draw_full(idx)
    finally:
        mm.close()
        os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
