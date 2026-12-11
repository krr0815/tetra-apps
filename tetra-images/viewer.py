#!/usr/bin/env python3
"""Tetra Images: browse JPG/PNG from a directory on /dev/fb0.

Based on Demo_ImageViewer from CardputerZero/AppBuilder (MIT License),
extended by Tetra Shinonome (AI): evdev keyboard input, thumbnail grid with
paging, zoom/pan, lockscreen set/restore, key help, folder picker.
Version: 1.2.5 (based on Demo_ImageViewer / demo-imgview 0.1)

Usage: viewer.py [dir] [start_name]
Without <dir>, the folder saved by the in-app picker (f key) is used,
falling back to ~/Pictures. With start_name (a file name inside <dir>),
start directly in full view at that image; otherwise start with the
thumbnail grid.
Keys: hjkl/arrows move, Enter open, +/- zoom, s lockscreen, f folder,
i help.
"""

import errno
import grp
import json
import mmap
import os
import select
import subprocess
import sys
import time

from PIL import Image, ImageDraw, ImageFont

FONT_PATH = "/usr/share/APPLaunch/share/font/NotoSansCJK-Regular.ttc"
FONT_FALLBACK = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"


def ui_font():
    for path in (FONT_PATH, FONT_FALLBACK):
        try:
            return ImageFont.truetype(path, 12)
        except OSError:
            continue
    return ImageFont.load_default()


def fit_text(draw, text, font, max_w):
    if draw.textlength(text, font=font) <= max_w:
        return text
    while text and draw.textlength(text + "~", font=font) > max_w:
        text = text[:-1]
    return text + "~"


FB_DEV = "/dev/fb0"
W, H = 320, 170
BPP = 2
EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp")


def rgb565(r, g, b):
    return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)


def image_to_rgb565(img):
    # numpy conversion: pure-Python pixel loop took ~245 ms/frame
    import numpy as np
    arr = np.asarray(img.convert("RGB"), dtype=np.uint16)
    v = ((arr[:, :, 0] >> 3) << 11) | ((arr[:, :, 1] >> 2) << 5) \
        | (arr[:, :, 2] >> 3)
    return v.astype("<u2").tobytes()


def list_images(d):
    try:
        files = sorted(f for f in os.listdir(d) if f.lower().endswith(EXTS))
    except OSError:
        files = []
    return [os.path.join(d, f) for f in files]


CONFIG_PATH = os.path.expanduser("~/.config/tetra-images/config.json")


def load_saved_dir():
    try:
        with open(CONFIG_PATH) as fh:
            d = json.load(fh).get("dir")
        if d and os.path.isdir(d):
            return d
    except (OSError, ValueError):
        pass
    return None


def save_dir(d):
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w") as fh:
            json.dump({"dir": d}, fh)
        return True
    except OSError:
        return False


def list_subdirs(d):
    try:
        names = sorted(
            f for f in os.listdir(d)
            if not f.startswith(".") and os.path.isdir(os.path.join(d, f))
        )
    except OSError:
        names = []
    return names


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
    font = ui_font()
    y = 18
    for line in lines:
        draw.text((10, y), line, fill=(255, 255, 255), font=font)
        y += 18
    return canvas


_kbd_dev = None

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


_key_pending = []


def read_key():
    if _key_pending:
        return _key_pending.pop(0)
    # Patched by Tetra: read the physical keyboard via evdev instead of
    # stdin (APPLaunch has no TTY, so stdin never delivers key presses).
    # ESC: short press returns "\x1b" on release; holding 3s raises EscExit
    # with a "Hold ESC to Exit" overlay meanwhile.
    try:
        dev = _open_kbd()
    except Exception:
        return ""
    import evdev
    keymap = {
        evdev.ecodes.KEY_L: "l", evdev.ecodes.KEY_D: "d",
        evdev.ecodes.KEY_N: "n", evdev.ecodes.KEY_RIGHT: "l",
        evdev.ecodes.KEY_H: "h", evdev.ecodes.KEY_A: "a",
        evdev.ecodes.KEY_P: "p", evdev.ecodes.KEY_LEFT: "h",
        evdev.ecodes.KEY_ENTER: "\n", evdev.ecodes.KEY_KPENTER: "\n",
        evdev.ecodes.KEY_J: "j", evdev.ecodes.KEY_DOWN: "j",
        evdev.ecodes.KEY_K: "k", evdev.ecodes.KEY_UP: "k",
        evdev.ecodes.KEY_EQUAL: "+", evdev.ecodes.KEY_KPPLUS: "+",
        evdev.ecodes.KEY_MINUS: "-", evdev.ecodes.KEY_KPMINUS: "-",
        evdev.ecodes.KEY_0: "0",
        evdev.ecodes.KEY_S: "s",
        evdev.ecodes.KEY_I: "?", evdev.ecodes.KEY_F1: "?",
        evdev.ecodes.KEY_F: "f",
    }
    # esc-active-check: ESC may already be held from app startup
    if _esc["since"] is None:
        try:
            if evdev.ecodes.KEY_ESC in dev.active_keys():
                _esc["since"] = time.monotonic()
        except Exception:
            pass
    deadline = time.monotonic() + 0.2
    while True:
        remain = deadline - time.monotonic()
        if remain <= 0 and _esc["since"] is None:
            return ""
        wait = 0.02 if _esc["since"] is not None else max(0.0, min(remain, 0.05))
        dr, _, _ = select.select([dev.fd], [], [], wait)
        if dr:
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
                    if ev.value == 1 and ev.code in keymap:
                        _key_pending.append(keymap[ev.code])
                if _key_pending:
                    return _key_pending.pop(0)
            except OSError:
                return ""
        _esc_poll()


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

    if len(sys.argv) >= 2:
        d = sys.argv[1]
    else:
        d = load_saved_dir() or os.path.expanduser("~/Pictures")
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
        _esc_font = ui_font()
        def _esc_show(held):
            mm.seek(0)
            mm.write(image_to_rgb565(esc_overlay_img(_esc_font, held)))
        set_esc_overlay(_esc_show)
    except OSError as e:
        print("ERROR: mmap(%s) failed: %s" % (FB_DEV, e), file=sys.stderr)
        os.close(fd)
        return 5

    try:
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
            font = ui_font()
            if not files:
                lines = [
                    "No images here",
                    d if len(d) < 38 else "..." + d[-35:],
                    "f : change folder",
                    "Hold ESC : quit",
                ]
                y = 30
                for line in lines:
                    draw.text((10, y), line, fill=(255, 255, 255), font=font)
                    y += 22
                mm.seek(0)
                mm.write(image_to_rgb565(canvas))
                return
            base = (sel // (COLS * 2)) * (COLS * 2)
            for j, path in enumerate(files[base:base + COLS * 2]):
                i = base + j
                cx = (j % COLS) * CW
                cy = (j // COLS) * CH
                th = get_thumb(path)
                canvas.paste(th, (cx + (CW - th.width) // 2, cy + 3))
                name = fit_text(draw, os.path.basename(path), font, CW - 8)
                draw.text((cx + 4, cy + CH - 16), name,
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
            font = ui_font()
            lines = [
                ("Images - Key Help", (255, 210, 0)),
                ("[Grid]", (120, 220, 130)),
                (" hjkl / arrows : move", (220, 220, 220)),
                (" Enter : open  Hold ESC : quit", (220, 220, 220)),
                (" f : change folder", (220, 220, 220)),
                ("[Full view]", (120, 220, 130)),
                (" + / - : zoom    0 : reset", (220, 220, 220)),
                (" hjkl : pan / prev-next", (220, 220, 220)),
                (" s : set lockscreen", (220, 220, 220)),
                (" d : default lockscreen", (220, 220, 220)),
                (" Esc / Enter : back", (220, 220, 220)),
                ("Press any key", (140, 140, 140)),
            ]
            y = 4
            for text, color in lines:
                draw.text((8, y), text, fill=color, font=font)
                y += 15
            mm.seek(0)
            mm.write(image_to_rgb565(canvas))

        def folder_picker():
            """Browse directories; on choose, switch d/files and save."""
            nonlocal d, files, idx, mode
            cur = os.path.abspath(d)
            if not os.path.isdir(cur):
                cur = os.path.expanduser("~")
            sel = 0
            while True:
                subs = list_subdirs(cur)
                entries = [("[Use this folder]", None)]
                parent = os.path.dirname(cur)
                if parent != cur:
                    entries.append(("..", parent))
                entries += [(name + "/", os.path.join(cur, name))
                            for name in subs]
                sel = min(sel, len(entries) - 1)
                canvas = Image.new("RGB", (W, H), (10, 10, 16))
                draw = ImageDraw.Draw(canvas)
                font = ui_font()
                title = fit_text(draw, cur, font, W - 16)
                draw.text((8, 4), title, fill=(255, 210, 0), font=font)
                draw.text((8, 20), "%d images here" % len(list_images(cur)),
                          fill=(140, 140, 140), font=font)
                rows = 8
                base = (sel // rows) * rows
                y = 40
                for j, (label, _path) in enumerate(entries[base:base + rows]):
                    i = base + j
                    label = fit_text(draw, label, font, W - 32)
                    color = (255, 210, 0) if i == sel else (220, 220, 220)
                    prefix = "> " if i == sel else "  "
                    draw.text((8, y), prefix + label, fill=color, font=font)
                    y += 16
                mm.seek(0)
                mm.write(image_to_rgb565(canvas))
                k = ""
                while not k:
                    k = read_key()
                if k == "\x1b":
                    return False
                elif k in ("j", "n"):
                    sel = (sel + 1) % len(entries)
                elif k in ("k", "p"):
                    sel = (sel - 1) % len(entries)
                elif k in ("h", "a"):
                    if parent != cur:
                        cur = parent
                        sel = 0
                elif k in ("\n", "l"):
                    label, path = entries[sel]
                    if path is None:
                        d = cur
                        files = list_images(d)
                        idx = 0
                        mode = "grid"
                        _thumbs.clear()
                        save_dir(d)
                        return True
                    cur = path
                    sel = 0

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
                    draw_grid(idx)
                    continue
                if k == "f":
                    if folder_picker():
                        show_msg("Folder: " + (
                            d if len(d) < 30 else "..." + d[-27:]))
                    draw_grid(idx)
                    continue
                if not files:
                    draw_grid(idx)
                    continue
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
    except EscExit:
        pass
    finally:
        mm.close()
        os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
