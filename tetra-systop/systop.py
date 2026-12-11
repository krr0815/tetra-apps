#!/usr/bin/env python3
"""tetra-systop: htop-like process monitor for Cardputer Zero (320x170 fb).

Author: Tetra Shinonome (AI)
Version: 1.0.3
An original implementation inspired by htop's interface concept;
no code from htop is used.
Aggregate + per-process CPU/MEM, optimized layout for
the 320x170 LCD. Keys (evdev): j/k or Up/Down scroll, s toggles
CPU/MEM sort, hold ESC (3s) or q quits.
"""
import os
import sys
import time
import mmap
import select
import shutil

W, H = 320, 170
FB = "/dev/fb0"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
FONT_CJK = "/usr/share/APPLaunch/share/font/NotoSansCJK-Regular.ttc"

try:
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
    import evdev
except ImportError:
    np = None


def image_to_rgb565(img):
    arr = np.asarray(img, dtype=np.uint16)
    r = (arr[:, :, 0] >> 3) << 11
    g = (arr[:, :, 1] >> 2) << 5
    b = arr[:, :, 2] >> 3
    return (r | g | b).astype("<u2").tobytes()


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
    keymap = {
        evdev.ecodes.KEY_Q: "q",
        evdev.ecodes.KEY_J: "j", evdev.ecodes.KEY_DOWN: "j",
        evdev.ecodes.KEY_K: "k", evdev.ecodes.KEY_UP: "k",
        evdev.ecodes.KEY_S: "s", evdev.ecodes.KEY_TAB: "\t",
        evdev.ecodes.KEY_G: "g", evdev.ecodes.KEY_L: "l",
        evdev.ecodes.KEY_H: "h",
        evdev.ecodes.KEY_I: "i", evdev.ecodes.KEY_F1: "?",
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
                    if ev.value == 1 and ev.code in keymap:
                        _key_pending.append(keymap[ev.code])
                if _key_pending:
                    return _key_pending.pop(0)
            except (BlockingIOError, OSError):
                pass
        _esc_poll()


def read_total_cpu():
    with open("/proc/stat") as f:
        parts = f.readline().split()
    vals = [int(x) for x in parts[1:]]
    return sum(vals), vals[3] + vals[4]  # total, idle+iowait


def read_procs():
    procs = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        pid = int(name)
        try:
            with open(f"/proc/{pid}/stat", "rb") as f:
                raw = f.read().decode("utf-8", "replace")
            lp = raw.rindex(")")
            comm = raw[raw.index("(") + 1:lp]
            rest = raw[lp + 2:].split()
            ticks = int(rest[11]) + int(rest[12])  # utime + stime
            rss_kb = 0
            with open(f"/proc/{pid}/status") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        rss_kb = int(line.split()[1])
                        break
            procs[pid] = (ticks, rss_kb, comm)
        except (OSError, ValueError, IndexError):
            continue
    return procs


def read_mem():
    total = avail = 0
    with open("/proc/meminfo") as f:
        for line in f:
            if line.startswith("MemTotal:"):
                total = int(line.split()[1])
            elif line.startswith("MemAvailable:"):
                avail = int(line.split()[1])
    return total, total - avail


def read_temp():
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return int(f.read().strip()) / 1000.0
    except OSError:
        return 0.0


def read_net_status():
    iface = read_default_iface()
    if iface:
        return f"{iface} {read_ip(iface)}"
    states = []
    for cand in ("wlan0", "bnep0"):
        try:
            with open(f"/sys/class/net/{cand}/operstate") as f:
                states.append(f.read().strip())
        except OSError:
            continue
    if states and all(s != "up" for s in states):
        return "OFF"
    return "none"


def read_battery():
    import glob
    for cap in glob.glob("/sys/class/power_supply/*/capacity"):
        try:
            with open(cap) as f:
                pct = f.read().strip()
            status = ""
            try:
                with open(cap.replace("capacity", "status")) as f:
                    status = f.read().strip()
            except OSError:
                pass
            return f"{pct}% {status}".strip()
        except OSError:
            continue
    return "-"


def read_default_iface():
    try:
        with open("/proc/net/route") as f:
            lines = f.readlines()[1:]
        for line in lines:
            parts = line.split()
            if len(parts) > 1 and parts[1] == "00000000":
                return parts[0]
    except OSError:
        pass
    return None


def read_ip(iface):
    import socket
    import fcntl
    import struct
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        return socket.inet_ntoa(fcntl.ioctl(
            s.fileno(), 0x8915,
            struct.pack("256s", iface[:15].encode()))[20:24])
    except OSError:
        return "-"
    finally:
        s.close()


def static_sysinfo():
    info = []
    try:
        with open("/etc/hostname") as f:
            info.append(("HOST", f.read().strip()))
    except OSError:
        pass
    try:
        with open("/etc/os-release") as f:
            for line in f:
                if line.startswith("PRETTY_NAME="):
                    info.append(("OS", line.split("=", 1)[1].strip().strip('"')))
                    break
    except OSError:
        pass
    u = os.uname()
    info.append(("KERNEL", f"{u.release} {u.machine}"))
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("Model"):
                    info.append(("BOARD", line.split(":", 1)[1].strip()))
                    break
    except OSError:
        pass
    return info


def bar_color(pct):
    if pct >= 90:
        return (255, 80, 80)
    if pct >= 65:
        return (255, 200, 60)
    return (80, 220, 100)


def draw_bar(draw, x, y, w, pct, label):
    draw.rectangle([x, y, x + w, y + 9], outline=(120, 120, 120))
    fill = int((w - 2) * min(pct, 100) / 100)
    if fill > 0:
        draw.rectangle([x + 1, y + 1, x + 1 + fill, y + 8], fill=bar_color(pct))
    draw.text((x + w + 4, y - 1), label, fill=(230, 230, 230), font=draw.font)


def main():
    if np is None:
        print("numpy/PIL/evdev missing", file=sys.stderr)
        return 1
    ncpu = os.cpu_count() or 1
    font = ImageFont.truetype(FONT, 13)
    font_b = ImageFont.truetype(FONT, 13)
    try:
        font_cjk = ImageFont.truetype(FONT_CJK, 13)
    except OSError:
        font_cjk = font

    fb = open(FB, "r+b")
    mm = mmap.mmap(fb.fileno(), W * H * 2, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
    def _esc_show(held):
        mm.seek(0)
        mm.write(image_to_rgb565(esc_overlay_img(font, held)))
    set_esc_overlay(_esc_show)
    try:
        prev_total, prev_idle = read_total_cpu()
        prev_procs = read_procs()
        time.sleep(0.5)
        sort_mem = False
        offset = 0
        page = 0
        sys_static = static_sysinfo()

        def show_help():
            img = Image.new("RGB", (W, H), (10, 10, 16))
            draw = ImageDraw.Draw(img)
            draw.text((6, 4), "SysTop - Key Help", fill=(255, 210, 0),
                      font=font_b)
            lines = [
                ("[Page 1: Processes]", (120, 220, 130)),
                (" j/k scroll   h/l page", (225, 225, 225)),
                (" g top    s sort CPU/MEM", (225, 225, 225)),
                ("[Page 2: System]", (120, 220, 130)),
                (" Tab switch page", (225, 225, 225)),
                (" j/k scroll", (225, 225, 225)),
                ("[Common]", (120, 220, 130)),
                (" i / F1 this help", (225, 225, 225)),
                (" Hold ESC / q quit", (225, 225, 225)),
                ("Press any key", (150, 150, 150)),
            ]
            y = 20
            for text, color in lines:
                draw.text((8, y), text, fill=color, font=font)
                y += 15
            mm.seek(0)
            mm.write(image_to_rgb565(img))
        while True:
            total, idle = read_total_cpu()
            procs = read_procs()
            d_total = max(total - prev_total, 1)
            cpu_pct = 100.0 * (1 - (idle - prev_idle) / d_total)
            rows = []
            for pid, (ticks, rss_kb, comm) in procs.items():
                pticks = prev_procs.get(pid, (ticks, rss_kb, comm))[0]
                pcpu = (ticks - pticks) / d_total * 100.0 * ncpu
                rows.append((pid, pcpu, rss_kb, comm))
            prev_total, prev_idle, prev_procs = total, idle, procs

            mem_total, mem_used = read_mem()
            mem_pct = 100.0 * mem_used / max(mem_total, 1)
            for i, (pid, pcpu, rss_kb, comm) in enumerate(rows):
                rows[i] = (pid, pcpu, 100.0 * rss_kb / max(mem_total, 1), comm, rss_kb)
            rows.sort(key=lambda r: r[2] if sort_mem else r[1], reverse=True)

            img = Image.new("RGB", (W, H), (0, 0, 0))
            draw = ImageDraw.Draw(img)
            draw.font = font
            temp = read_temp()
            draw.text((2, 0), "CPU", fill=(150, 255, 170), font=font_b)
            draw_bar(draw, 32, 2, 84, cpu_pct, f"{cpu_pct:3.0f}% {temp:.0f}C")
            draw.text((196, 0), f"{ncpu}core", fill=(160, 160, 160), font=font)
            draw.text((2, 16), "MEM", fill=(150, 255, 170), font=font_b)
            draw_bar(draw, 32, 18, 84, mem_pct,
                     f"{mem_used // 1024}/{mem_total // 1024}M")
            if page == 0:
                sort_label = "MEM" if sort_mem else "CPU"
                draw.text((196, 16), f"sort:{sort_label}", fill=(160, 160, 160), font=font)
            else:
                draw.text((196, 16), "page 2/2", fill=(160, 160, 160), font=font)

            visible = (H - 50) // 15
            if page == 0:
                draw.rectangle([0, 32, W, 47], fill=(30, 60, 35))
                head = f"{'PID':>6} {'CPU%':>5} {'MEM%':>5} "
                draw.text((2, 34), head, fill=(220, 255, 220), font=font)
                draw.text((2 + draw.textlength(head, font=font), 34),
                          "COMMAND", fill=(220, 255, 220), font=font)
                offset = max(0, min(offset, max(len(rows) - visible, 0)))
                y = 50
                for pid, pcpu, pmem, comm, _rss in rows[offset:offset + visible]:
                    prefix = f"{pid:>6} {pcpu:4.0f}% {pmem:4.1f}% "
                    col = (255, 220, 120) if pcpu >= 50 else (215, 215, 215)
                    draw.text((2, y), prefix, fill=col, font=font)
                    draw.text((2 + draw.textlength(prefix, font=font), y),
                              comm[:20], fill=col, font=font_cjk)
                    y += 15
            else:
                draw.rectangle([0, 32, W, 47], fill=(30, 60, 35))
                draw.text((2, 34), "SYSTEM INFO", fill=(220, 255, 220), font=font)
                with open("/proc/uptime") as f:
                    up = int(float(f.read().split()[0]))
                uh, um = up // 3600, (up % 3600) // 60
                du = shutil.disk_usage("/")
                dyn = [
                    ("UPTIME", f"{uh}h {um:02d}m"),
                    ("LOAD", " ".join(f"{x:.2f}" for x in os.getloadavg())),
                    ("DISK /", f"{du.used / 2**30:.1f}/{du.total / 2**30:.0f}G "
                               f"{100 * du.used / du.total:.0f}%"),
                    ("BATT", read_battery()),
                    ("NET", read_net_status()),
                ]
                lines = sys_static + dyn
                offset = max(0, min(offset, max(len(lines) - visible, 0)))
                y = 50
                for label, value in lines[offset:offset + visible]:
                    draw.text((2, y), f"{label:<7}", fill=(150, 255, 170), font=font)
                    draw.text((62, y), value[:32], fill=(225, 225, 225), font=font_cjk)
                    y += 15
            mm.seek(0)
            mm.write(image_to_rgb565(img))

            # wait ~1s, polling keys
            deadline = time.time() + 1.0
            while time.time() < deadline:
                k = read_key(0.1)
                if not k:
                    continue
                if k == "q":
                    return 0
                if k == "\x1b":
                    break
                if k in ("i", "?"):
                    show_help()
                    while not read_key(0.2):
                        pass
                    break
                if k == "\t":
                    page = 1 - page
                    offset = 0
                    break
                if k == "j":
                    offset += 1
                    break
                if k == "k":
                    offset -= 1
                    break
                if k == "l":
                    offset += visible
                    break
                if k == "h":
                    offset -= visible
                    break
                if k == "g":
                    offset = 0
                    break
                if k == "s":
                    sort_mem = not sort_mem
                    offset = 0
                    break
    except EscExit:
        pass
    finally:
        mm.close()
        fb.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
