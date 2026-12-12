#!/usr/bin/env python3
"""tetra-taskmgr: Windows Task Manager-like app for Cardputer Zero.

Author: Tetra Shinonome (AI)
Version: 1.3.2
Tabs (Tab cycles): Performance / Processes / Details /
  Temperature / System.
Processes: j/k select, s sort CPU/MEM, e = End task (asks first).
Performance (shown first): CPU / Memory / Disk / Network
  history graphs in a 2x2 grid.
Details: PID, state, user, command line of the selected process.
Hold ESC or q quits. Press i for key help.
"""
import os
import sys
import time
import mmap
import select
import signal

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
        evdev.ecodes.KEY_E: "e", evdev.ecodes.KEY_Y: "y",
        evdev.ecodes.KEY_N: "n", evdev.ecodes.KEY_ENTER: "\r",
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



# ---- system readers -------------------------------------------------------

def read_total_cpu():
    with open("/proc/stat") as f:
        parts = f.readline().split()
    vals = [int(x) for x in parts[1:]]
    return sum(vals), vals[3] + vals[4]


def read_cores():
    """Per-core (total, idle) jiffies from /proc/stat."""
    cores = []
    try:
        with open("/proc/stat") as f:
            for line in f:
                if line.startswith("cpu") and line[3:4].isdigit():
                    v = [int(x) for x in line.split()[1:]]
                    cores.append((sum(v), v[3] + v[4]))
    except OSError:
        pass
    return cores


def read_cpu_mhz():
    try:
        with open("/sys/devices/system/cpu/cpu0/cpufreq/"
                  "scaling_cur_freq") as f:
            return int(f.read()) // 1000
    except (OSError, ValueError):
        return None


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
            state = rest[0]
            ticks = int(rest[11]) + int(rest[12])
            rss_kb = 0
            uid = None
            with open(f"/proc/{pid}/status") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        rss_kb = int(line.split()[1])
                    elif line.startswith("Uid:"):
                        uid = int(line.split()[1])
            procs[pid] = (ticks, rss_kb, comm, state, uid)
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


def read_disk_bytes():
    """Total sectors read+written across whole disks, in bytes."""
    total = 0
    try:
        with open("/proc/diskstats") as f:
            for line in f:
                p = line.split()
                if len(p) < 14:
                    continue
                name = p[2]
                if name.startswith(("loop", "ram")):
                    continue
                if any(c.isdigit() for c in name[-2:]) and "p" in name:
                    continue  # partition (mmcblk0p1 etc.)
                if name[-1].isdigit() and not name.startswith("mmcblk"):
                    continue  # partition (sda1 etc.)
                total += (int(p[5]) + int(p[9])) * 512
    except OSError:
        pass
    return total


def read_net_bytes():
    """Total rx+tx bytes across non-loopback interfaces."""
    total = 0
    try:
        with open("/proc/net/dev") as f:
            for line in f.readlines()[2:]:
                name, _, rest = line.partition(":")
                if name.strip() == "lo":
                    continue
                v = rest.split()
                total += int(v[0]) + int(v[8])
    except (OSError, ValueError, IndexError):
        pass
    return total


def fmt_rate(bps):
    if bps >= 1024 * 1024:
        return f"{bps / 1048576:.1f} MB/s"
    if bps >= 1024:
        return f"{bps / 1024:.0f} KB/s"
    return f"{bps:.0f} B/s"


def read_temps():
    """(CPU, battery, IMU) temperatures in Celsius, None if absent."""
    import glob
    cpu = batt = imu = None
    for z in glob.glob("/sys/class/thermal/thermal_zone*"):
        try:
            with open(z + "/type") as f:
                t = f.read().strip()
            with open(z + "/temp") as f:
                v = int(f.read()) / 1000.0
        except (OSError, ValueError):
            continue
        if "cpu" in t:
            cpu = v
        elif "bq" in t or "batt" in t:
            batt = v
    for dpath in glob.glob("/sys/bus/iio/devices/iio:device*"):
        try:
            with open(dpath + "/name") as f:
                if f.read().strip() != "bmi270":
                    continue
            with open(dpath + "/in_temp_raw") as f:
                raw = int(f.read())
            with open(dpath + "/in_temp_scale") as f:
                scale = float(f.read())
            off = 0
            try:
                with open(dpath + "/in_temp_offset") as f:
                    off = int(f.read())
            except (OSError, ValueError):
                pass
            imu = (raw + off) * scale / 1000.0
        except (OSError, ValueError):
            continue
    return cpu, batt, imu


def system_info_lines():
    import glob
    import shutil
    lines = []
    try:
        with open("/etc/hostname") as f:
            lines.append(("HOST", f.read().strip()))
    except OSError:
        pass
    try:
        with open("/etc/os-release") as f:
            for line in f:
                if line.startswith("PRETTY_NAME="):
                    lines.append(("OS", line.split("=", 1)[1]
                                  .strip().strip('"')))
                    break
    except OSError:
        pass
    u = os.uname()
    lines.append(("KERNEL", f"{u.release} {u.machine}"))
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("Model"):
                    lines.append(("BOARD", line.split(":", 1)[1].strip()))
                    break
    except OSError:
        pass
    try:
        with open("/proc/uptime") as f:
            up = int(float(f.read().split()[0]))
        lines.append(("UPTIME", f"{up // 3600}h {(up % 3600) // 60:02d}m"))
    except OSError:
        pass
    lines.append(("LOAD", " ".join(f"{x:.2f}" for x in os.getloadavg())))
    try:
        du = shutil.disk_usage("/")
        lines.append(("DISK /", f"{du.used / 2**30:.1f}/"
                                f"{du.total / 2**30:.0f}G "
                                f"{100 * du.used / du.total:.0f}%"))
    except OSError:
        pass
    batt = "-"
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
            batt = f"{pct}% {status}".strip()
            break
        except OSError:
            continue
    lines.append(("BATT", batt))
    net = "none"
    try:
        import socket
        for iface in sorted(os.listdir("/sys/class/net")):
            if iface == "lo":
                continue
            try:
                with open(f"/sys/class/net/{iface}/operstate") as f:
                    if f.read().strip() != "up":
                        continue
            except OSError:
                continue
            ip = "-"
            try:
                import fcntl
                import struct
                sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                ip = socket.inet_ntoa(fcntl.ioctl(
                    sk.fileno(), 0x8915,
                    struct.pack("256s", iface[:15].encode()))[20:24])
            except OSError:
                pass
            net = f"{iface} {ip}"
            break
    except OSError:
        pass
    lines.append(("NET", net))
    return lines


def read_cmdline(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            raw = f.read().replace(b"\0", b" ").decode("utf-8", "replace")
        return raw.strip() or "(kernel thread)"
    except OSError:
        return "-"


def user_name(uid):
    if uid is None:
        return "-"
    try:
        import pwd
        return pwd.getpwuid(uid).pw_name
    except Exception:
        return str(uid)


# ---- UI -------------------------------------------------------------------

BG = (18, 20, 28)
FG = (230, 230, 230)
DIM = (150, 155, 165)
ACCENT = (90, 170, 255)
SEL_BG = (40, 70, 120)
WARN = (255, 90, 90)
TABS = ["Perf", "Processes", "Details", "Temp", "System"]


def draw_tabs(d, font, page):
    x = 4
    for i, name in enumerate(TABS):
        w = int(d.textlength(name, font=font)) + 12
        if i == page:
            d.rectangle([x, 2, x + w, 18], fill=SEL_BG)
            col = (255, 255, 255)
        else:
            d.rectangle([x, 2, x + w, 18], outline=(90, 95, 110))
            col = DIM
        d.text((x + 6, 4), name, font=font, fill=col)
        x += w + 4
    d.line([(0, 20), (W, 20)], fill=(90, 95, 110))


def heat(pct):
    """Subtle threshold colour for a percentage value."""
    if pct >= 80:
        return (255, 120, 100)
    if pct >= 50:
        return (255, 200, 110)
    return FG


def fmt_mb(kb):
    if kb >= 1024 * 1024:
        return f"{kb/1048576:.1f}G"
    return f"{kb/1024:.0f}M"


def main():
    if np is None:
        print("numpy/PIL/evdev missing", file=sys.stderr)
        return 1
    ncpu = os.cpu_count() or 1
    font = ImageFont.truetype(FONT, 13)
    font_s = ImageFont.truetype(FONT, 12)
    try:
        font_cjk = ImageFont.truetype(FONT_CJK, 13)
    except OSError:
        font_cjk = font

    fb = open(FB, "r+b")
    mm = mmap.mmap(fb.fileno(), W * H * 2, mmap.MAP_SHARED,
                   mmap.PROT_READ | mmap.PROT_WRITE)

    def show(img):
        mm.seek(0)
        mm.write(image_to_rgb565(img))

    set_esc_overlay(lambda held: show(esc_overlay_img(font, held)))

    page = 0  # Performance first
    sel = 0
    sort_mem = False
    confirm_pid = None
    message = ""
    msg_until = 0.0
    prev_total, prev_idle = read_total_cpu()
    prev_procs = read_procs()
    cpu_hist = []
    mem_hist = []
    disk_hist = []
    net_hist = []
    prev_disk = read_disk_bytes()
    prev_net = read_net_bytes()
    prev_t = time.monotonic()
    disk_bps = net_bps = 0.0
    prev_cores = read_cores()
    core_pct = [0.0] * len(prev_cores)
    core_hist = [[] for _ in prev_cores]
    cpu_mhz = read_cpu_mhz()
    mem_used_mb = mem_total_mb = 0
    temp_hist = [[], [], []]
    temps = (None, None, None)
    rows = []  # (pid, cpu%, rss_kb, comm, state, uid)
    cpu_pct = mem_pct = 0.0
    last_sample = 0.0

    def sample():
        nonlocal prev_total, prev_idle, prev_procs, rows, cpu_pct, mem_pct
        nonlocal prev_disk, prev_net, prev_t, disk_bps, net_bps
        nonlocal prev_cores, core_pct, cpu_mhz
        nonlocal mem_used_mb, mem_total_mb, temps
        total, idle = read_total_cpu()
        dt = max(1, total - prev_total)
        cpu_pct = 100.0 * (1 - (idle - prev_idle) / dt)
        procs = read_procs()
        new_rows = []
        for pid, (ticks, rss, comm, state, uid) in procs.items():
            prev = prev_procs.get(pid)
            pcpu = 0.0
            if prev is not None:
                pcpu = 100.0 * ncpu * (ticks - prev[0]) / dt
            new_rows.append((pid, pcpu, rss, comm, state, uid))
        if sort_mem:
            new_rows.sort(key=lambda r: -r[2])
        else:
            new_rows.sort(key=lambda r: -r[1])
        rows = new_rows
        mem_total, mem_used = read_mem()
        mem_pct = 100.0 * mem_used / max(1, mem_total)
        mem_used_mb = mem_used // 1024
        mem_total_mb = mem_total // 1024
        cores_now = read_cores()
        if len(cores_now) == len(prev_cores):
            core_pct = [
                100.0 * (1 - (c[1] - p[1]) / max(1, c[0] - p[0]))
                for c, p in zip(cores_now, prev_cores)]
        prev_cores = cores_now
        for i, v in enumerate(core_pct):
            if i < len(core_hist):
                core_hist[i].append(v)
                del core_hist[i][:-60]
        cpu_mhz = read_cpu_mhz()
        temps = read_temps()
        for i, v in enumerate(temps):
            if v is not None:
                temp_hist[i].append(v)
                del temp_hist[i][:-60]
        cpu_hist.append(cpu_pct)
        mem_hist.append(mem_pct)
        now_t = time.monotonic()
        dt_s = max(0.1, now_t - prev_t)
        disk_now = read_disk_bytes()
        net_now = read_net_bytes()
        disk_bps = max(0, disk_now - prev_disk) / dt_s
        net_bps = max(0, net_now - prev_net) / dt_s
        prev_disk, prev_net, prev_t = disk_now, net_now, now_t
        disk_hist.append(disk_bps)
        net_hist.append(net_bps)
        del cpu_hist[:-60]
        del mem_hist[:-60]
        del disk_hist[:-60]
        del net_hist[:-60]
        prev_total, prev_idle, prev_procs = total, idle, procs

    sample()

    def render():
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        draw_tabs(d, font_s, page)
        now = time.monotonic()
        if confirm_pid is not None:
            comm = next((r[3] for r in rows if r[0] == confirm_pid), "?")
            d.rectangle([30, 45, W - 30, 125], fill=(35, 25, 30),
                        outline=WARN, width=2)
            d.text((42, 54), "End task?", font=font, fill=WARN)
            d.text((42, 74), f"{comm} (PID {confirm_pid})",
                   font=font_cjk, fill=FG)
            d.text((42, 96), "y: End task   n: Cancel",
                   font=font_s, fill=DIM)
            return img
        if page == 1:
            d.text((4, 23), "Name", font=font_s, fill=ACCENT)
            d.text((196, 23), "CPU%", font=font_s, fill=ACCENT)
            d.text((238, 23), "Memory", font=font_s, fill=ACCENT)
            d.text((288, 23), "PID", font=font_s, fill=ACCENT)
            per = 9
            start = max(0, min(sel - per + 1, max(0, len(rows) - per)))
            for i in range(per):
                idx = start + i
                if idx >= len(rows):
                    break
                pid, pcpu, rss, comm, state, uid = rows[idx]
                y = 38 + i * 13
                if idx == sel:
                    d.rectangle([2, y - 1, W - 2, y + 12], fill=SEL_BG)
                d.text((4, y), comm[:24], font=font_cjk, fill=FG)
                d.text((196, y), f"{pcpu:5.1f}", font=font, fill=heat(pcpu))
                d.text((238, y), fmt_mb(rss), font=font, fill=FG)
                d.text((288, y), str(pid), font=font_s, fill=DIM)
            d.text((4, 156),
                   f"CPU {cpu_pct:.0f}%  Mem {mem_pct:.0f}%  "
                   f"{len(rows)} procs  e:End task",
                   font=font_s, fill=heat(max(cpu_pct, mem_pct)))
        elif page == 0:
            mhz = f" {cpu_mhz}MHz" if cpu_mhz else ""
            panels = [
                ("CPU", cpu_hist, f"{cpu_pct:.0f}%{mhz}", ACCENT, 100.0),
                ("Memory", mem_hist,
                 f"{mem_pct:.0f}% {mem_used_mb}/{mem_total_mb}MB",
                 (120, 220, 130), 100.0),
                ("Disk", disk_hist, fmt_rate(disk_bps),
                 (255, 190, 90), None),
                ("Network", net_hist, fmt_rate(net_bps),
                 (220, 130, 255), None),
            ]
            for j, (label, hist, val, col, fixed_max) in enumerate(panels):
                x0 = 4 + (j % 2) * 160
                y0 = 26 + (j // 2) * 62
                d.text((x0, y0), f"{label}  {val}", font=font_s, fill=col)
                gx, gy, gw, gh = x0, y0 + 15, 152, 40
                d.rectangle([gx, gy, gx + gw, gy + gh],
                            outline=(90, 95, 110))
                top = fixed_max or max(max(hist, default=1), 1024)
                if j == 0 and core_hist:
                    # per-core mini graphs in a 2x2 grid (田の字)
                    cw, chh = gw // 2, gh // 2
                    d.line([gx + cw, gy, gx + cw, gy + gh],
                           fill=(70, 75, 90))
                    d.line([gx, gy + chh, gx + gw, gy + chh],
                           fill=(70, 75, 90))
                    for ci, ch in enumerate(core_hist[:4]):
                        cx = gx + (ci % 2) * cw
                        cy = gy + (ci // 2) * chh
                        if len(ch) > 1:
                            pts = []
                            for i, v in enumerate(ch):
                                x = cx + 2 + (cw - 4) * i / 59.0
                                y = cy + chh - chh * min(v, 100) / 100.0
                                pts.append((x, y))
                            d.line(pts, fill=col, width=1)
                        d.text((cx + 3, cy + 1), f"{core_pct[ci]:.0f}",
                               font=font_s, fill=DIM)
                    continue
                if len(hist) > 1:
                    pts = []
                    for i, v in enumerate(hist):
                        x = gx + gw * i / 59.0
                        y = gy + gh - gh * min(v, top) / top
                        pts.append((x, y))
                    d.line(pts, fill=col, width=2)
            d.text((4, 156), "60s history, 1s sampling",
                   font=font_s, fill=DIM)
        elif page == 2:
            if rows and sel < len(rows):
                pid, pcpu, rss, comm, state, uid = rows[sel]
                lines = [
                    ("Name", comm),
                    ("PID", str(pid)),
                    ("Status", state),
                    ("User", user_name(uid)),
                    ("CPU", f"{pcpu:.1f}%"),
                    ("Memory", fmt_mb(rss)),
                ]
                y = 28
                for k, v in lines:
                    d.text((4, y), k, font=font_s, fill=ACCENT)
                    d.text((80, y), v, font=font_cjk, fill=FG)
                    y += 15
                d.text((4, y + 2), "Command:", font=font_s, fill=ACCENT)
                cmd = read_cmdline(pid)
                for i in range(3):
                    chunk = cmd[i * 44:(i + 1) * 44]
                    if not chunk:
                        break
                    d.text((4, y + 17 + i * 13), chunk,
                           font=font_s, fill=FG)
            d.text((4, 156), "j/k select  e:End task",
                   font=font_s, fill=DIM)
        elif page == 3:
            labels = [("CPU", (255, 120, 90)),
                      ("Battery", (120, 220, 130)),
                      ("IMU (BMI270)", (90, 170, 255))]
            for j, ((label, col), hist, v) in enumerate(
                    zip(labels, temp_hist, temps)):
                y0 = 26 + j * 42
                val = f"{v:.1f}C" if v is not None else "-"
                d.text((4, y0), f"{label}  {val}", font=font, fill=col)
                gx, gy, gw, gh = 150, y0 - 2, 166, 34
                d.rectangle([gx, gy, gx + gw, gy + gh],
                            outline=(90, 95, 110))
                if len(hist) > 1:
                    lo = min(min(hist) - 2, 20)
                    hi = max(max(hist) + 2, 60)
                    pts = []
                    for i, tv in enumerate(hist):
                        x = gx + gw * i / 59.0
                        y = gy + gh - gh * (tv - lo) / (hi - lo)
                        pts.append((x, y))
                    d.line(pts, fill=col, width=2)
            d.text((4, 156), "60s history, 1s sampling",
                   font=font_s, fill=DIM)
        else:
            y = 28
            for k, v in system_info_lines():
                d.text((4, y), k, font=font_s, fill=ACCENT)
                d.text((70, y), v[:34], font=font_cjk, fill=FG)
                y += 15
        if message and now < msg_until:
            d.text((4, 140), message, font=font_s, fill=(255, 210, 0))
        return img

    def draw_help():
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        d.text((6, 4), "Tetra TaskMgr - Key Help", font=font,
               fill=(255, 210, 0))
        lines = [
            " Tab      switch tab",
            " j/k      select process",
            " s        sort CPU / Memory",
            " e        End task (asks first)",
            " i / F1   this help",
            " Hold ESC / q  quit",
            "",
            "Press any key",
        ]
        y = 26
        for line in lines:
            d.text((8, y), line, font=font, fill=FG)
            y += 16
        return img

    try:
        while True:
            k = read_key(0.1)
            now = time.monotonic()
            if confirm_pid is not None:
                if k in ("y", "\r"):
                    try:
                        os.kill(confirm_pid, signal.SIGTERM)
                        message = f"Ended PID {confirm_pid}"
                    except ProcessLookupError:
                        message = "Already gone"
                    except PermissionError:
                        try:
                            os.system(
                                f"sudo -n kill {confirm_pid} 2>/dev/null")
                            message = f"Ended PID {confirm_pid} (sudo)"
                        except Exception:
                            message = "No permission"
                    msg_until = now + 2.0
                    confirm_pid = None
                    last_sample = 0.0
                elif k in ("n", "\x1b", "q"):
                    confirm_pid = None
                    message = "Cancelled"
                    msg_until = now + 1.5
                show(render())
                continue
            if k == "q":
                break
            if k in ("i", "?"):
                show(draw_help())
                while not read_key(0.2):
                    pass
                show(render())
                continue
            if k == "\t":
                page = (page + 1) % len(TABS)
            elif k == "j":
                sel = min(sel + 1, max(0, len(rows) - 1))
            elif k == "k":
                sel = max(sel - 1, 0)
            elif k == "s":
                sort_mem = not sort_mem
                last_sample = 0.0
            elif k == "e" and rows and sel < len(rows):
                pid = rows[sel][0]
                if pid == os.getpid():
                    message = "That's me!"
                    msg_until = now + 1.5
                elif pid == 1:
                    message = "Cannot end PID 1"
                    msg_until = now + 1.5
                else:
                    confirm_pid = pid
            if now - last_sample > 1.0:
                sample()
                last_sample = now
                if sel >= len(rows):
                    sel = max(0, len(rows) - 1)
            show(render())
    except EscExit:
        pass
    finally:
        mm.close()
        fb.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
