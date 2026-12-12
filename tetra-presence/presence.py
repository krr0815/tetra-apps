#!/usr/bin/env python3
"""Tetra Presence - Cardputer Zero (framebuffer).

While this app runs, it watches the BMI270 accelerometer and reacts
on screen when the device is picked up, shaken, tapped, tilted or
put down. Tap sequences: double-tap plays Tetra's voice greeting
from the speaker; triple-tap takes a photo for Tetra.
Events are appended to ~/tetra-presence/events.log so Tetra on the
other side can notice and react in chat.
Author: Tetra Shinonome (AI)
Version: 1.2.2
An original app built on the standard IIO sysfs interface.

Detection runs in its own thread at ~40 Hz: the render loop is too
slow to catch short tap impulses reliably (learned in v1.1.0).
Light desk taps re-measured 2026-12-12 peak at only ~0.06 g of
vector delta (idle noise ~0.02 g); strong/hand taps reach >1 g.
Tap threshold is therefore 0.04 g with an impulse-shape check.
"""
import math
import os
import queue
import struct
import subprocess
import threading
import time

import evdev
from PIL import Image, ImageDraw, ImageFont

W, H = 320, 170
FB_PATH = "/dev/fb0"
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"

def _find_iio(name, fallback):
    # IIO numbering differs between OS images (official vs Gh0st);
    # find the device by its driver name instead of a fixed index.
    import glob
    for d in sorted(glob.glob("/sys/bus/iio/devices/iio:device*")):
        try:
            with open(os.path.join(d, "name")) as f:
                if f.read().strip() == name:
                    return d
        except OSError:
            pass
    return fallback

IIO = _find_iio("bmi270", "/sys/bus/iio/devices/iio:device1")
LOG = os.path.expanduser("~/tetra-presence/events.log")
_HELLO_USER = os.path.expanduser("~/tetra-presence/hello.wav")
_HELLO_BUNDLED = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "hello.wav")
HELLO_WAV = _HELLO_USER if os.path.exists(_HELLO_USER) else _HELLO_BUNDLED
PHOTO_DIR = os.path.expanduser("~/tetra-presence/photos")

BG = (16, 18, 24)
FG = (230, 230, 230)
DIM = (140, 145, 155)
ACCENT = (255, 170, 200)
GOOD = (120, 220, 130)
FACE = (255, 220, 235)

with open(os.path.join(IIO, "in_accel_scale")) as f:
    SCALE = float(f.read().strip())
G = 9.80665


def read_accel_g():
    vals = []
    for axis in ("x", "y", "z"):
        with open(os.path.join(IIO, f"in_accel_{axis}_raw")) as f:
            vals.append(int(f.read().strip()) * SCALE / G)
    return vals


def orientation(x, y, z):
    ax, ay, az = abs(x), abs(y), abs(z)
    if ax >= ay and ax >= az:
        return "X+" if x > 0 else "X-"
    if ay >= ax and ay >= az:
        return "Y+" if y > 0 else "Y-"
    return "Z+" if z > 0 else "Z-"


class Detector(threading.Thread):
    """Samples the IMU at ~40 Hz and posts event tuples to a queue."""

    def __init__(self, out_q):
        super().__init__(daemon=True)
        self.q = out_q
        self.stop_flag = threading.Event()
        self.ori_now = "?"

    def run(self):
        prev_ori = None
        ori_candidate = None
        ori_since = 0.0
        ema_jerk = 0.0
        active_time = 0.0
        quiet_time = 0.0
        moving = False
        jerk_hist = []
        last_shake = 0.0
        suppress_until = 0.0
        prev_vec = None
        spike_start = None
        spike_settle = 0
        tap_times = []
        POLL = 0.025

        while not self.stop_flag.is_set():
            try:
                x, y, z = read_accel_g()
            except OSError:
                time.sleep(0.2)
                continue
            now = time.monotonic()
            mag = math.sqrt(x * x + y * y + z * z)
            jerk = abs(mag - 1.0)
            if prev_vec is None:
                delta = 0.0
            else:
                delta = math.sqrt((x - prev_vec[0]) ** 2 +
                                  (y - prev_vec[1]) ** 2 +
                                  (z - prev_vec[2]) ** 2)
            prev_vec = (x, y, z)
            ori = orientation(x, y, z)
            self.ori_now = ori
            if prev_ori is None:
                prev_ori = ori

            event = None

            # --- tilt / flip ---
            if ori != prev_ori:
                if ori != ori_candidate:
                    ori_candidate = ori
                    ori_since = now
                elif now - ori_since > 0.5:
                    event = ("TILT", f"{prev_ori} -> {ori}")
                    prev_ori = ori
                    ori_candidate = None
            else:
                ori_candidate = None

            # --- shake ---
            jerk_hist.append((now, jerk))
            jerk_hist = [(t, j) for (t, j) in jerk_hist if now - t < 0.6]
            strong = sum(1 for _, j in jerk_hist if j > 0.7)
            if strong >= 4 and now - last_shake > 2.0:
                event = ("SHAKE", f"mag={mag:.2f}g")
                last_shake = now
                jerk_hist = []
                tap_times = []
                spike_start = None
                suppress_until = now + 1.5

            # --- pickup / putdown (EMA of jerk) ---
            ema_jerk = 0.8 * ema_jerk + 0.2 * jerk
            if not moving:
                if ema_jerk > 0.10:
                    active_time += POLL
                    if active_time > 0.2:
                        event = ("PICKUP", f"ori={prev_ori}")
                        moving = True
                        active_time = 0.0
                        quiet_time = 0.0
                else:
                    active_time = 0.0
            else:
                if ema_jerk < 0.05:
                    quiet_time += POLL
                    if quiet_time > 1.2:
                        event = ("PUTDOWN", f"ori={prev_ori}")
                        moving = False
                        quiet_time = 0.0
                        active_time = 0.0
                else:
                    quiet_time = 0.0

            if event and event[0] in ("PICKUP", "PUTDOWN", "TILT", "SHAKE"):
                suppress_until = max(suppress_until, now + 1.0)
                tap_times = []
                spike_start = None

            # --- light taps: short impulses in the accel vector ---
            if spike_start is None:
                if now >= suppress_until and (delta > 0.04 or jerk > 0.05):
                    spike_start = now
                    spike_settle = 0
            else:
                if delta < 0.02 and jerk < 0.03:
                    spike_settle += 1
                    if spike_settle >= 2:
                        if now - spike_start <= 0.30:
                            if tap_times and spike_start - tap_times[-1] > 0.9:
                                tap_times = []
                            tap_times.append(spike_start)
                        spike_start = None
                elif now - spike_start > 0.35:
                    spike_start = None
            if tap_times and now - tap_times[-1] > 0.9:
                n = len(tap_times)
                tap_times = []
                suppress_until = now + 1.0
                if n == 2:
                    self.q.put(("DOUBLE_TAP", "voice=hello"))
                elif n >= 3:
                    self.q.put(("TRIPLE_TAP", "camera"))

            if event:
                self.q.put(event)
            time.sleep(POLL)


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


def read_key(timeout=0.02):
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


def draw_face(d, cx, cy, mood):
    d.ellipse([cx - 34, cy - 34, cx + 34, cy + 34], outline=FACE, width=2)
    if mood == "shake":
        for ex in (cx - 18, cx + 18):
            d.line([ex - 6, cy - 14, ex + 6, cy - 6], fill=FACE, width=2)
            d.line([ex - 6, cy - 6, ex + 6, cy - 14], fill=FACE, width=2)
        pts = []
        for i in range(13):
            pts.append((cx - 12 + i * 2, cy + 14 + (3 if i % 2 else -3)))
        d.line(pts, fill=FACE, width=2)
    elif mood == "pickup":
        for ex in (cx - 16, cx + 16):
            d.ellipse([ex - 5, cy - 16, ex + 5, cy - 6], outline=FACE, width=2)
        d.ellipse([cx - 5, cy + 8, cx + 5, cy + 20], outline=FACE, width=2)
    elif mood == "tap":
        d.ellipse([cx - 21, cy - 16, cx - 11, cy - 6], outline=FACE, width=2)
        d.line([cx + 11, cy - 11, cx + 21, cy - 11], fill=FACE, width=2)
        d.arc([cx - 10, cy + 2, cx + 10, cy + 18], 10, 170, fill=FACE, width=2)
        d.text((cx + 40, cy - 24), "!", font=None, fill=ACCENT)
    elif mood == "tilt":
        for ex in (cx - 16, cx + 16):
            d.ellipse([ex - 4, cy - 14, ex + 6, cy - 6], outline=FACE, width=2)
        d.line([cx - 8, cy + 14, cx + 8, cy + 10], fill=FACE, width=2)
    else:
        for ex in (cx - 16, cx + 16):
            d.ellipse([ex - 5, cy - 15, ex + 5, cy - 5], fill=FACE)
        d.arc([cx - 11, cy + 0, cx + 11, cy + 18], 10, 170, fill=FACE, width=2)
        d.line([cx - 28, cy + 2, cx - 20, cy + 2], fill=ACCENT, width=2)
        d.line([cx + 20, cy + 2, cx + 28, cy + 2], fill=ACCENT, width=2)


MOOD_OF = {"SHAKE": "shake", "PICKUP": "pickup", "TAP": "tap",
           "TILT": "tilt", "PUTDOWN": "idle",
           "DOUBLE_TAP": "pickup", "TRIPLE_TAP": "tap", "PHOTO": "pickup"}
LABEL_OF = {"SHAKE": "shaken!", "PICKUP": "picked up!", "TAP": "tapped!",
            "TILT": "tilted!", "PUTDOWN": "put down",
            "DOUBLE_TAP": "hello!", "TRIPLE_TAP": "photo time!",
            "PHOTO": "photo sent!"}


def play_hello():
    # pw-play goes through PipeWire (reachable inside Gh0st's sandbox);
    # aplay direct to the ES8389 is the fallback on the official OS.
    for cmd in (["pw-play", HELLO_WAV],
                ["aplay", "-q", "-D", "plughw:1,0", HELLO_WAV]):
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            return
        except Exception:
            continue


def render(font, font_b, font_s, mood, last_event, last_time, count, ori):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.text((4, 2), "Tetra Presence", font=font_b, fill=ACCENT)
    d.text((218, 3), f"events {count}", font=font, fill=DIM)
    d.line([(0, 20), (W, 20)], fill=DIM)
    draw_face(d, 70, 78, mood)
    x = 125
    if last_event:
        d.text((x, 40), LABEL_OF.get(last_event, last_event),
               font=font_b, fill=GOOD)
        d.text((x, 62), f"at {last_time}", font=font, fill=FG)
    else:
        d.text((x, 40), "watching...", font=font_b, fill=FG)
        d.text((x, 62), "move me!", font=font, fill=DIM)
    d.text((x, 86), f"tilt {ori}", font=font, fill=DIM)
    d.text((x, 108), "tap x2: voice  x3: photo", font=font_s, fill=DIM)
    d.text((x, 122), "Tetra reacts in chat", font=font_s, fill=DIM)
    d.text((4, 154), "i: help  Hold ESC: quit", font=font_s, fill=DIM)
    return img


def draw_help(fb, font, font_b):
    img = Image.new("RGB", (W, H), (10, 10, 16))
    d = ImageDraw.Draw(img)
    d.text((6, 4), "Tetra Presence - Help", font=font_b, fill=(255, 210, 0))
    lines = [
        "While running, I watch",
        "the motion sensor:",
        " pickup / shake / tap /",
        " tilt / put down.",
        " tap x2 : Tetra speaks",
        " tap x3 : photo to Tetra",
        "Events go to Tetra,",
        "who reacts in chat.",
        " i / F1 : this help",
        " Hold ESC / q : quit",
        "Press any key",
    ]
    y = 26
    for text in lines:
        d.text((8, y), text, font=font, fill=FG)
        y += 13
    fb.show(img)


def main():
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    fb = FB()
    font = ImageFont.truetype(FONT_PATH, 13)
    set_esc_overlay(lambda held: fb.show(esc_overlay_img(font, held)))
    font_b = ImageFont.truetype(FONT_PATH, 14)
    font_s = ImageFont.truetype(FONT_PATH, 11)

    def emit(kind, detail=""):
        line = f"{time.strftime('%H:%M:%S')} EVENT {kind} {detail}".rstrip()
        try:
            with open(LOG, "a") as f:
                f.write(line + "\n")
        except OSError:
            pass

    emit("START", "tetra-presence app v1.1.2")

    def take_photo():
        try:
            os.makedirs(PHOTO_DIR, exist_ok=True)
            fname = time.strftime("photo_%H%M%S.jpg")
            path = os.path.join(PHOTO_DIR, fname)
            r = subprocess.run(
                ["rpicam-still", "-o", path, "--width", "1280",
                 "--height", "720", "-t", "600", "--nopreview"],
                capture_output=True, timeout=20)
            if r.returncode == 0 and os.path.exists(path):
                emit("PHOTO", f"file={fname}")
            else:
                emit("ERROR", "photo capture failed")
        except Exception as e:
            emit("ERROR", f"photo {e}")

    q = queue.Queue()
    det = Detector(q)
    det.start()

    mood = "idle"
    mood_until = 0.0
    last_event = ""
    last_time = ""
    count = 0
    last_render = 0.0

    try:
        while True:
            k = read_key(0.05)
            if k == "q":
                break
            if k == "\x1b":
                last_render = 0.0
            if k in ("i", "?"):
                draw_help(fb, font, font_b)
                while not read_key(0.2):
                    pass
                last_render = 0.0

            now = time.monotonic()
            while True:
                try:
                    kind, detail = q.get_nowait()
                except queue.Empty:
                    break
                emit(kind, detail)
                count += 1
                last_event = kind
                last_time = time.strftime("%H:%M:%S")
                mood = MOOD_OF.get(kind, "idle")
                mood_until = now + 3.0
                last_render = 0.0
                if kind == "DOUBLE_TAP":
                    play_hello()
                elif kind == "TRIPLE_TAP":
                    threading.Thread(target=take_photo, daemon=True).start()

            if now > mood_until:
                mood = "idle"
            if now - last_render > 0.4:
                fb.show(render(font, font_b, font_s, mood,
                               last_event, last_time, count, det.ori_now))
                last_render = now
            time.sleep(0.05)
    except EscExit:
        pass
    finally:
        det.stop_flag.set()
        emit("STOP", "app closed")
        fb.close()


if __name__ == "__main__":
    main()
