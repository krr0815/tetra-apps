#!/usr/bin/env python3
"""tetra-systop: htop-like process monitor for Cardputer Zero (320x170 fb).

Author: Tetra Shinonome (AI)
Version: 1.0.0
An original implementation inspired by htop's interface concept;
no code from htop is used.
Aggregate + per-process CPU/MEM, optimized layout for
the 320x170 LCD. Keys (evdev): j/k or Up/Down scroll, s toggles
CPU/MEM sort, Esc/q quits.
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
    r, _, _ = select.select([dev.fd], [], [], timeout)
    if not r:
        return ""
    keymap = {
        evdev.ecodes.KEY_ESC: "\x1b", evdev.ecodes.KEY_Q: "q",
        evdev.ecodes.KEY_J: "j", evdev.ecodes.KEY_DOWN: "j",
        evdev.ecodes.KEY_K: "k", evdev.ecodes.KEY_UP: "k",
        evdev.ecodes.KEY_S: "s", evdev.ecodes.KEY_TAB: "\t",
        evdev.ecodes.KEY_G: "g", evdev.ecodes.KEY_L: "l",
        evdev.ecodes.KEY_H: "h",
        evdev.ecodes.KEY_I: "i", evdev.ecodes.KEY_F1: "?",
    }
    out = ""
    try:
        for ev in dev.read():
            if ev.type == evdev.ecodes.EV_KEY and ev.value == 1:
                out = keymap.get(ev.code, out)
    except (BlockingIOError, OSError):
        pass
    return out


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
    font = ImageFont.truetype(FONT, 11)
    font_b = ImageFont.truetype(FONT, 11)

    fb = open(FB, "r+b")
    mm = mmap.mmap(fb.fileno(), W * H * 2, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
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
                (" Esc / q quit", (225, 225, 225)),
                ("Press any key", (150, 150, 150)),
            ]
            y = 22
            for text, color in lines:
                draw.text((8, y), text, fill=color, font=font)
                y += 14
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
            draw.text((2, 1), "CPU", fill=(150, 255, 170), font=font_b)
            draw_bar(draw, 32, 3, 84, cpu_pct, f"{cpu_pct:3.0f}% {temp:.0f}C")
            draw.text((196, 1), f"{ncpu}core", fill=(160, 160, 160), font=font)
            draw.text((2, 15), "MEM", fill=(150, 255, 170), font=font_b)
            draw_bar(draw, 32, 17, 84, mem_pct,
                     f"{mem_used // 1024}/{mem_total // 1024}M")
            if page == 0:
                sort_label = "MEM" if sort_mem else "CPU"
                draw.text((196, 15), f"sort:{sort_label}", fill=(160, 160, 160), font=font)
            else:
                draw.text((196, 15), "page 2/2", fill=(160, 160, 160), font=font)

            visible = (H - 44) // 13
            if page == 0:
                draw.rectangle([0, 30, W, 42], fill=(30, 60, 35))
                draw.text((2, 30), f"{'PID':>6} {'CPU%':>5} {'MEM%':>5} COMMAND",
                          fill=(220, 255, 220), font=font)
                offset = max(0, min(offset, max(len(rows) - visible, 0)))
                y = 44
                for pid, pcpu, pmem, comm, _rss in rows[offset:offset + visible]:
                    line = f"{pid:>6} {pcpu:4.0f}% {pmem:4.1f}% {comm[:26]}"
                    col = (255, 220, 120) if pcpu >= 50 else (215, 215, 215)
                    draw.text((2, y), line, fill=col, font=font)
                    y += 13
            else:
                draw.rectangle([0, 30, W, 42], fill=(30, 60, 35))
                draw.text((2, 30), "SYSTEM INFO", fill=(220, 255, 220), font=font)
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
                y = 44
                for label, value in lines[offset:offset + visible]:
                    draw.text((2, y), f"{label:<7}", fill=(150, 255, 170), font=font)
                    draw.text((62, y), value[:38], fill=(225, 225, 225), font=font)
                    y += 13
            mm.seek(0)
            mm.write(image_to_rgb565(img))

            # wait ~1s, polling keys
            deadline = time.time() + 1.0
            while time.time() < deadline:
                k = read_key(0.1)
                if not k:
                    continue
                if k in ("\x1b", "q"):
                    return 0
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
    finally:
        mm.close()
        fb.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
