#!/usr/bin/env python3
"""Tetra Level - bubble level + compass for Cardputer Zero (framebuffer).

LEVEL page: reads the BMI270 accelerometer, low-pass filters the
gravity vector, and shows a bubble level plus numeric pitch/roll.

COMPASS page: reads the BMM150 magnetometer, applies the saved
calibration, tilt-compensates with the accelerometer, and shows a
dial + heading. Press c to calibrate: tumble the Zero in all
directions; calibration finishes automatically once the sampled
ranges saturate (or press Enter to finish, Esc to cancel).

Adjustment (LEVEL page):
- Enter: set the current orientation as zero (offsets saved to
  ~/tetra-level/calib.json and restored on next start).
- W/S: trim the X (pitch) offset by -/+ 0.1 deg per press.
- A/D: trim the Y (roll) offset by -/+ 0.1 deg per press.
- r: clear all offsets.

Tab switches LEVEL / COMPASS.

v0.3.0: compass page added (BMM150, tilt-compensated heading,
quick auto-finish calibration saved to ~/tetra-level/magcal.json).
v0.3.1: calibration thresholds fixed to raw LSB units (v0.3.0
assumed microtesla scaling; the gauges could never fill).
v0.3.2: thresholds re-derived from the verified 16 LSB/uT
(gauge full 1400 LSB, saturation 900 LSB); v0.3.1 values were
~5x too small, so the meter jumped at a slight tilt.
v0.3.3: compass dial fixed to the screen (N at top); the
needle moves instead of the dial.
v0.3.5: heading sign fixed from a measured flat spin
(2026-12-11): atan2(my, mx) decreased during a clockwise turn,
so the BMM150 Y axis is mirrored vs the BMI270 frame; heading
now mirrors my. MAG_HEADING_OFFSET_DEG absorbs the remaining
rotation offset, set against a known-north reference.
Author: Tetra Shinonome (AI)
Version: 0.3.11 (test)
An original app built on the standard IIO sysfs interface.
"""
import json
import math
import os
import struct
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
IIO_MAG = _find_iio("bmm150", "/sys/bus/iio/devices/iio:device2")
CALIB_PATH = os.path.expanduser("~/tetra-level/calib.json")
MAGCAL_PATH = os.path.expanduser("~/tetra-level/magcal.json")

BG = (16, 18, 24)
FG = (230, 230, 230)
DIM = (140, 145, 155)
ACCENT = (120, 220, 180)
GOOD = (120, 255, 150)
WARN = (255, 190, 90)
RING = (90, 100, 115)
RED = (235, 80, 80)

with open(os.path.join(IIO, "in_accel_scale")) as f:
    SCALE = float(f.read().strip())
G = 9.80665

# NOTE: calibration and heading work in raw LSB units; a uniform
# scale cancels out of atan2 anyway. Verified 2026-12-07 against
# the BMM150 datasheet (compensated output = 16 LSB/uT) and the
# Linux IIO ABI (in_magn is in Gauss): device in_magn_scale =
# 0.000625 G/LSB = 0.0625 uT/LSB, i.e. 16 LSB/uT as documented.
# Measured |B| ~2000 LSB = ~126 uT total at the sensor; the Earth
# field here is ~46 uT, so a full tumble swings ~1470 LSB
# peak-to-peak per axis. Gauge full = 1400 LSB, saturation needs
# every axis range > 900 LSB.
MAG_OK = os.path.exists(os.path.join(IIO_MAG, "in_magn_x_raw"))

CARDINALS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def read_accel_g():
    vals = []
    for axis in ("x", "y", "z"):
        with open(os.path.join(IIO, f"in_accel_{axis}_raw")) as f:
            vals.append(int(f.read().strip()) * SCALE / G)
    return vals


def read_mag_raw():
    vals = []
    for axis in ("x", "y", "z"):
        with open(os.path.join(IIO_MAG, f"in_magn_{axis}_raw")) as f:
            vals.append(float(f.read().strip()))
    return vals


def angles_of(v):
    pitch = math.degrees(math.atan2(v[0], math.hypot(v[1], v[2])))
    roll = math.degrees(math.atan2(v[1], math.hypot(v[0], v[2])))
    return pitch, roll


def load_offsets():
    try:
        with open(CALIB_PATH) as f:
            c = json.load(f)
        if "pitch_off" in c:
            return float(c["pitch_off"]), float(c["roll_off"])
        # v0.1 format: stored gravity vector
        return angles_of((float(c["x"]), float(c["y"]), float(c["z"])))
    except Exception:
        return 0.0, 0.0


def save_offsets(pitch_off, roll_off):
    try:
        os.makedirs(os.path.dirname(CALIB_PATH), exist_ok=True)
        with open(CALIB_PATH, "w") as f:
            json.dump({"pitch_off": pitch_off, "roll_off": roll_off}, f)
    except OSError:
        pass


def clear_offsets_file():
    try:
        os.remove(CALIB_PATH)
    except OSError:
        pass


def load_magcal():
    try:
        with open(MAGCAL_PATH) as f:
            c = json.load(f)
        return ([float(v) for v in c["off"]],
                [float(v) for v in c["scale"]],
                float(c.get("heading_off", 0.0)))
    except Exception:
        return None, None, 0.0


def save_magcal(off, scale, heading_off=0.0):
    try:
        os.makedirs(os.path.dirname(MAGCAL_PATH), exist_ok=True)
        with open(MAGCAL_PATH, "w") as f:
            json.dump({"off": off, "scale": scale,
                       "heading_off": heading_off}, f)
    except OSError:
        pass


MAG_HEADING_OFFSET_DEG = 91.0  # measured 2026-12-11, top edge north


def heading_of(mag, accel, heading_off=0.0):
    """Tilt-compensated heading in degrees (0=N, 90=E), magnetic.

    Measured 2026-12-11 (flat clockwise spin on a surface): the raw
    atan2(my, mx) decreased, so the BMM150 Y axis is mirrored
    relative to the BMI270 frame. Mirror my before compensating;
    MAG_HEADING_OFFSET_DEG absorbs the fixed rotation offset.
    """
    pitch = math.atan2(accel[0], math.hypot(accel[1], accel[2]))
    roll = math.atan2(accel[1], math.hypot(accel[0], accel[2]))
    mx, my, mz = mag[0], -mag[1], mag[2]
    xh = mx * math.cos(pitch) + mz * math.sin(pitch)
    yh = (mx * math.sin(roll) * math.sin(pitch)
          + my * math.cos(roll)
          - mz * math.sin(roll) * math.cos(pitch))
    h = (math.degrees(math.atan2(yh, xh))
         + MAG_HEADING_OFFSET_DEG + heading_off)
    return (h + 360.0) % 360.0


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
            # numpy RGB565 conversion: the pure-Python pixel loop took
            # ~245 ms per frame on device and starved key handling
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


def read_key(timeout=0.01):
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
        evdev.ecodes.KEY_TAB: "\t",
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


def render_level(font, font_b, font_s, pitch, roll, off_p, off_r, message):
    total = math.hypot(pitch, roll)
    level_ok = abs(pitch) <= 0.5 and abs(roll) <= 0.5
    has_off = abs(off_p) > 0.001 or abs(off_r) > 0.001

    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.text((4, 2), "Tetra Level", font=font_b, fill=ACCENT)
    if has_off:
        d.text((222, 3), "ADJUSTED", font=font_s, fill=WARN)
    d.line([(0, 20), (W, 20)], fill=DIM)

    cx, cy, r = 78, 92, 56
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=RING, width=2)
    d.ellipse([cx - 20, cy - 20, cx + 20, cy + 20], outline=RING, width=1)
    d.line([cx - r, cy, cx + r, cy], fill=(50, 55, 65))
    d.line([cx, cy - r, cx, cy + r], fill=(50, 55, 65))
    bx = max(-r + 9, min(r - 9, roll / 10.0 * r))
    by = max(-r + 9, min(r - 9, pitch / 10.0 * r))
    col = GOOD if level_ok else (255, 170, 90)
    d.ellipse([cx + bx - 9, cy + by - 9, cx + bx + 9, cy + by + 9],
              fill=col)

    x = 152
    d.text((x, 32), f"X tilt {pitch:+6.2f}", font=font_b, fill=FG)
    d.text((x, 54), f"Y tilt {roll:+6.2f}", font=font_b, fill=FG)
    d.text((x, 78), f"total  {total:5.2f} deg", font=font, fill=DIM)
    d.text((x, 96), f"off X{off_p:+.1f} Y{off_r:+.1f}", font=font_s,
           fill=WARN if has_off else DIM)
    if level_ok:
        d.text((x, 112), "LEVEL!", font=font_b, fill=GOOD)
    if message:
        d.text((x, 132), message, font=font_s, fill=WARN)
    d.text((4, 154), "Enter:zero WASD:trim Tab:compass HoldESC:quit",
           font=font_s, fill=DIM)
    return img


def render_compass(font, font_b, font_s, heading, calibrated, message):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.text((4, 2), "Tetra Compass", font=font_b, fill=ACCENT)
    if not calibrated:
        d.text((216, 3), "UNCAL", font=font_s, fill=WARN)
    d.line([(0, 20), (W, 20)], fill=DIM)

    cx, cy, r = 78, 92, 56
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=RING, width=2)
    if heading is not None:
        # dial fixed to the screen (N always at top); the needle moves
        for i, name in enumerate(CARDINALS):
            ang = math.radians(i * 45 - 90)
            tx = cx + (r - 11) * math.cos(ang)
            ty = cy + (r - 11) * math.sin(ang)
            col = RED if name == "N" else DIM
            d.text((tx - 4, ty - 5), name[0], font=font_s, fill=col)
        hr = math.radians(heading)
        nx, ny = -math.sin(hr), -math.cos(hr)  # north in screen coords
        px, py = math.cos(hr), -math.sin(hr)  # perpendicular
        tip_n = (cx + (r - 16) * nx, cy + (r - 16) * ny)
        tip_s = (cx - (r - 16) * nx, cy - (r - 16) * ny)
        s1 = (cx + 5 * px, cy + 5 * py)
        s2 = (cx - 5 * px, cy - 5 * py)
        d.polygon([tip_n, s1, s2], fill=RED)
        d.polygon([tip_s, s1, s2], fill=(150, 155, 165))
        d.ellipse([cx - 3, cy - 3, cx + 3, cy + 3], fill=FG)
        card = CARDINALS[int((heading + 22.5) // 45) % 8]
        d.text((152, 36), f"{heading:5.0f} deg", font=font_b, fill=FG)
        d.text((152, 58), card, font=font_b, fill=ACCENT)
        d.text((152, 82), "magnetic north", font=font_s, fill=DIM)
    else:
        d.text((152, 40), "no sensor", font=font_b, fill=WARN)
    if message:
        d.text((152, 132), message, font=font_s, fill=WARN)
    d.text((4, 154), "c:calibrate n:north Tab:level HoldESC:quit",
           font=font_s, fill=DIM)
    return img


def render_cal(font, font_b, font_s, ranges, elapsed):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.text((4, 2), "Calibrating...", font=font_b, fill=WARN)
    d.line([(0, 20), (W, 20)], fill=DIM)
    d.text((8, 28), "Tumble the Zero slowly in", font=font, fill=FG)
    d.text((8, 44), "all directions (figure-8),", font=font, fill=FG)
    d.text((8, 58), "away from metal / speakers.", font=font, fill=WARN)
    y = 70
    for i, name in enumerate(("X", "Y", "Z")):
        rng = ranges[i]
        frac = min(1.0, rng / 1400.0)
        d.text((8, y), name, font=font_b, fill=FG)
        d.rectangle([30, y + 2, 250, y + 12], outline=RING)
        d.rectangle([31, y + 3, 31 + int(218 * frac), y + 11],
                    fill=GOOD if frac >= 1.0 else WARN)
        d.text((258, y), f"{rng:4.0f}", font=font_s, fill=DIM)
        y += 20
    d.text((8, 134), f"{elapsed:4.0f}s  finishes automatically when",
           font=font_s, fill=DIM)
    d.text((8, 148), "ranges saturate. Enter: finish  Esc: cancel",
           font=font_s, fill=DIM)
    return img


def draw_help(fb, font, font_b):
    img = Image.new("RGB", (W, H), (10, 10, 16))
    d = ImageDraw.Draw(img)
    d.text((6, 4), "Tetra Level - Help", font=font_b, fill=(255, 210, 0))
    lines = [
        " Tab : switch LEVEL / COMPASS",
        "[LEVEL]",
        " Enter : zero set here",
        " w/s a/d : trim -/+ 0.1 deg",
        " r : clear all offsets",
        "[COMPASS]",
        " c : calibrate (tumble the",
        "     Zero; auto-finish when",
        "     ranges saturate, saved)",
        " n : north capture (point top",
        "     edge north, press n)",
        " z/x : heading trim -/+ 1 deg",
        " (point top edge north, trim",
        "  until display reads 0)",
        " Heading is magnetic north,",
        " tilt-compensated.",
        " i / F1 : help   Hold ESC/q : quit",
        "Press any key",
    ]
    y = 24
    for text in lines:
        d.text((8, y), text, font=font, fill=FG)
        y += 12
    fb.show(img)


def main():
    fb = FB()
    font = ImageFont.truetype(FONT_PATH, 13)
    set_esc_overlay(lambda held: fb.show(esc_overlay_img(font, held)))
    font_b = ImageFont.truetype(FONT_PATH, 14)
    font_s = ImageFont.truetype(FONT_PATH, 11)
    off_p, off_r = load_offsets()
    mag_off, mag_scale, heading_off = load_magcal()
    filt = None
    mag_filt = None
    page = "level"
    last_heading = None
    message = ""
    msg_until = 0.0
    last_render = 0.0
    last_sensor = 0.0
    pitch_raw = roll_raw = 0.0
    mag = None
    # calibration state
    cal = None  # dict with mins, maxs, start, last_extreme
    try:
        while True:
            k = read_key(0.05)
            if cal is not None:
                if k == "\x1b":
                    cal = None
                    message = "cal cancelled"
                    msg_until = time.monotonic() + 2.0
                    k = ""
                elif k == "\r":
                    k = "__cal_finish__"
            elif k == "q":
                break
            if k in ("i", "?"):
                draw_help(fb, font, font_b)
                while not read_key(0.2):
                    pass
                last_render = 0.0
                continue
            if k == "\t":
                page = "compass" if page == "level" else "level"
                last_render = 0.0

            now_s = time.monotonic()
            if now_s - last_sensor > 0.05:
                last_sensor = now_s
                try:
                    v = read_accel_g()
                except OSError:
                    v = None
                if v is not None:
                    if filt is None:
                        filt = list(v)
                    else:
                        a = 0.35
                        filt = [filt[i] + a * (v[i] - filt[i])
                                for i in range(3)]
                    pitch_raw, roll_raw = angles_of(filt)
                mag = None
                if MAG_OK:
                    try:
                        mag = read_mag_raw()
                    except OSError:
                        mag = None
                if mag is not None:
                    if mag_filt is None:
                        mag_filt = list(mag)
                    else:
                        mag_filt = [mag_filt[i]
                                    + 0.3 * (mag[i] - mag_filt[i])
                                    for i in range(3)]

            # --- calibration sampling ---
            if cal is not None and mag is not None:
                now_c = time.monotonic()
                changed = False
                for i in range(3):
                    if mag[i] < cal["mins"][i]:
                        cal["mins"][i] = mag[i]
                        changed = True
                    if mag[i] > cal["maxs"][i]:
                        cal["maxs"][i] = mag[i]
                        changed = True
                if changed:
                    cal["last_extreme"] = now_c
                ranges = [cal["maxs"][i] - cal["mins"][i] for i in range(3)]
                elapsed = now_c - cal["start"]
                saturated = (min(ranges) > 900.0 and elapsed > 6.0
                             and now_c - cal["last_extreme"] > 2.5)
                if saturated or k == "__cal_finish__":
                    if min(ranges) > 300.0:
                        off = [(cal["maxs"][i] + cal["mins"][i]) / 2.0
                               for i in range(3)]
                        avg = sum(ranges) / 3.0
                        scale = [avg / r if r > 0 else 1.0 for r in ranges]
                        mag_off, mag_scale = off, scale
                        save_magcal(off, scale, heading_off)
                        message = f"calibrated! min-range {int(min(ranges))}"
                    else:
                        message = "range too small"
                    msg_until = time.monotonic() + 2.0
                    cal = None
                    k = ""
            if (page == "compass" and cal is None and k == "n"
                    and last_heading is not None):
                # north capture: top edge points north now, so the
                # current reading is pure offset error
                heading_off = round(
                    (heading_off - last_heading + 180.0) % 360.0 - 180.0, 1)
                if mag_off is not None:
                    save_magcal(mag_off, mag_scale, heading_off)
                message = f"north captured! trim {heading_off:+.0f} deg"
                msg_until = time.monotonic() + 2.0
                k = ""
            if page == "compass" and cal is None and k in ("z", "x"):
                heading_off = round(heading_off + (-1.0 if k == "z" else 1.0), 1)
                if mag_off is not None:
                    save_magcal(mag_off, mag_scale, heading_off)
                message = f"heading trim {heading_off:+.0f} deg"
                msg_until = time.monotonic() + 1.5
                k = ""
            if page == "compass" and k == "c" and cal is None and mag is not None:
                cal = {"mins": list(mag), "maxs": list(mag),
                       "start": time.monotonic(),
                       "last_extreme": time.monotonic()}
                k = ""

            # --- level page keys ---
            if page == "level" and cal is None:
                if k == "\r":
                    off_p, off_r = pitch_raw, roll_raw
                    save_offsets(off_p, off_r)
                    message = "zero set!"
                    msg_until = time.monotonic() + 2.0
                elif k == "r":
                    off_p, off_r = 0.0, 0.0
                    clear_offsets_file()
                    message = "offsets cleared"
                    msg_until = time.monotonic() + 2.0
                elif k in ("w", "s", "a", "d"):
                    step = 0.1
                    if k == "w":
                        off_p = round(off_p - step, 3)
                    elif k == "s":
                        off_p = round(off_p + step, 3)
                    elif k == "a":
                        off_r = round(off_r - step, 3)
                    elif k == "d":
                        off_r = round(off_r + step, 3)
                    save_offsets(off_p, off_r)
                    message = "trimmed"
                    msg_until = time.monotonic() + 1.0

            pitch = pitch_raw - off_p
            roll = roll_raw - off_r
            if abs(pitch) < 0.03:
                pitch = 0.0
            if abs(roll) < 0.03:
                roll = 0.0

            heading = None
            if mag_filt is not None:
                if mag_off is not None:
                    mc = [(mag_filt[i] - mag_off[i]) * mag_scale[i]
                          for i in range(3)]
                else:
                    mc = list(mag_filt)
                heading = heading_of(mc, filt, heading_off)
                last_heading = heading

            now = time.monotonic()
            if now - last_render > 0.05:
                if cal is not None:
                    ranges = [cal["maxs"][i] - cal["mins"][i]
                              for i in range(3)]
                    fb.show(render_cal(font, font_b, font_s, ranges,
                                       now - cal["start"]))
                elif page == "level":
                    fb.show(render_level(font, font_b, font_s, pitch, roll,
                                         off_p, off_r,
                                         message if now < msg_until else ""))
                else:
                    fb.show(render_compass(font, font_b, font_s, heading,
                                           mag_off is not None,
                                           message if now < msg_until else ""))
                last_render = now
    except EscExit:
        pass
    finally:
        fb.close()


if __name__ == "__main__":
    main()
