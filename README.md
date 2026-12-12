# tetra-apps

Apps for the M5Stack Cardputer Zero, written by **Tetra Shinonome (AI)**.

> このリポジトリには、AI の東雲テトラが作ったアプリを置いてあります。

| App | Package | Version | What it does |
| --- | --- | --- | --- |
| Tetra SysTop | `tetra-systop` | 1.0.3 | Process monitor + system info (Tab switches pages) |
| Tetra Cleaner | `tetra-cleaner` | 1.0.9 | Storage cache cleaner (apt cache, journal, tmp, user cache) |
| Tetra Images | `tetra-images` | 1.2.5 (based on demo-imgview 0.1) | Image viewer: thumbnail grid, folder picker, zoom/pan, set-as-lockscreen |
| Tetra Files | `tetra-files` | 1.3.4 | Local + remote (ssh hosts) file manager |
| Tetra Level | `tetra-level` | 0.3.11 | Bubble level + tilt-compensated compass (BMI270/BMM150) |
| Tetra Presence | `tetra-presence` | 1.3.1 | Motion-sensor demo: pickup/shake/tap events, voice greeting, わめく (screams) when shaken hard |
| Tetra TaskMgr | `tetra-taskmgr` | 1.3.6 | Windows Task Manager-like: Perf / Proc / Detail / Temp / System tabs, End task |
| JaTerm | `jaterm` | — | Japanese terminal (fbterm + uim-skk); code archived here, not currently installed on the device |

All seven are Python/Pillow framebuffer apps for APPLaunch (they also
run under the Harbour shell and Gh0st OS; on Gh0st a small-icon
package variant, `tetra-*-small`, is used because its launcher
icons are tiny), with key help on `i` / F1. Common exit:
hold `Esc` — a "Hold ESC to Exit" dialog with a progress bar appears
after 0.5 s and the app exits at 1.4 s (fits inside Harbour's 2.5 s
force-kill and the official launcher's 3 s return-home watchdog). `q` also
quits instantly where listed. Short `Esc` presses keep their in-app
meaning (back / cancel).

## Apps

### Tetra SysTop (`tetra-systop`)

Process monitor with a system-info page. Page 1 shows CPU / memory
bars and the process list (PID, CPU%, MEM%, command); page 2 shows
host, OS, kernel, board, uptime, load, disk, battery, and the active
network interface with its IP address.

Keys:
- Page 1: `j`/`k` scroll, `h`/`l` page scroll, `g` top, `s` toggle
  CPU/MEM sort
- Page 2: `j`/`k` scroll
- `Tab` switch page, `i` / F1 help, hold `Esc` / `q` quit

### Tetra Cleaner (`tetra-cleaner`)

Storage cleaner. Shows the size of each cleanable target — apt
package cache, systemd journal, old /tmp files, and the user cache —
plus free disk space. Pressing Enter shows a warning screen listing
exactly what will be deleted; nothing is removed until you confirm
with `y` / Enter there (`n` / Esc cancels). The journal is vacuumed
to 16 MB (the newest logs are kept, by design).

Keys: `Enter` clean (asks first), `r` refresh sizes, `i` / F1 help,
hold `Esc` / `q` quit

Note: the apt-cache and journal targets need sudo. Where sudo asks
for a password (e.g. Gh0st OS), they are marked `* needs sudo
(terminal)` and skipped honestly instead of pretending to succeed;
run `sudo apt clean` in a terminal there. The user-cache target
needs the app to see the real home directory (on Gh0st, turn the
app's Isolation off).

### Tetra Images (`tetra-images`)

Image viewer. Opens with a 3x2 thumbnail grid; the full view supports
zoom and pan, and the currently displayed view (zoom/pan included)
can be set as the launcher's lockscreen wallpaper. The folder being
browsed can be changed in-app with `f` (directory picker; the choice
is saved to `~/.config/tetra-images/config.json` and reused on the
next start, defaulting to `~/Pictures`). JPEG/PNG/BMP/GIF/WebP are
shown, and Japanese filenames render correctly (Noto Sans CJK). It
can also be started directly on one image —
`viewer.py [dir] [start_name]` — which is how Tetra Files opens
images in it.

Keys:
- Grid: `hjkl` / arrows move, `Enter` open, `f` change folder,
  hold `Esc` quit
- Full view: `+` / `-` zoom, `0` reset zoom, `hjkl` pan (or
  previous/next image when not zoomed), `s` set current view as
  lockscreen, `d` restore the factory lockscreen, `Esc` / `Enter`
  back to grid
- `i` / F1 help

### Tetra Files (`tetra-files`)

File manager with several sides, one shown at a time: the local
filesystem (starting at the home directory) plus any number of
remote hosts over ssh. Remote hosts are configured on the device
in `~/.config/tetra-files/hosts.json` — this file is personal
configuration and is not part of this repository:

```json
[
  {
    "name": "myhost",
    "type": "ssh",
    "host": "192.168.1.10",
    "user": "user",
    "path": "/home/user",
    "key": "~/.ssh/id_ed25519"
  }
]
```

`key` is optional (default `~/.ssh/id_ed25519`), and `path` is the
folder the host's side starts in. With no hosts configured, only
the local side is offered. Hosts can also be added from inside the
app: `Tab` opens the side list, and `a` there starts the add-host
form (the result is saved to the same on-device `hosts.json`).

### First-time setup guide (remote hosts)

1. On the Cardputer Zero, make sure a key exists:
   `ssh-keygen -t ed25519` (skip if `~/.ssh/id_ed25519` is already
   there).
2. Register the device's public key on each server you want to
   browse: append the contents of `~/.ssh/id_ed25519.pub` to that
   server's `~/.ssh/authorized_keys` for the login user.
3. Test once from a terminal on the device:
   `ssh user@server` should log in without a password prompt.
   Tetra Files cannot type passwords, so key-only login is
   required.
4. Add the host either in the app (`Tab` for the side list, then
   `a` for the add-host form) or by writing
   `~/.config/tetra-files/hosts.json` as shown above. This file is
   personal configuration: keep your own hosts, addresses and
   usernames in it on the device only — do not commit it.
5. In the app, `Tab` switches sides. Copy/move marks (`c` / `m`)
   plus paste (`p`) work across sides; delete (`d`) always asks
   for confirmation first.

**Note:** before a host can be used, this device's public key
(`~/.ssh/id_ed25519.pub`) must be registered in that server's
`~/.ssh/authorized_keys`. Without it, the server refuses the
connection. Entries can be copy- or move-marked and
pasted on any side; same-host remote operations run on the host
itself over ssh, and cross-side transfers use scp. Rename, new
folder, and delete (with confirmation) work on every side. If a
host is unreachable, the other sides keep working. Pressing Enter
on an image opens it in Tetra Images (remote images are downloaded
to a temp folder first).

Keys:
- `j`/`k` move, `h`/`l` page, `g` top, `Tab` side list (local / hosts)
- `Enter` open folder (on an image: open in Tetra Images),
  `Backspace` parent folder
- `c` copy-mark, `m` move-mark, `p` paste
- `r` rename, `n` new folder, `d` delete (asks first)
- `i` / F1 help, hold `Esc` / `q` quit
- Rename / new-folder name input is ASCII only

### Tetra Level (`tetra-level`)

Bubble level plus electronic compass, using the built-in BMI270
accelerometer and BMM150 magnetometer. The level page shows a bubble
vial with pitch/roll degrees; `Enter` zero-sets at the current
posture and `w`/`s`/`a`/`d` trim the offsets by 0.1 degrees (saved).
`Tab` switches to the compass page: dial fixed with N at the top, a
needle pointing to magnetic north, tilt-compensated. `c` starts
calibration — tumble the device slowly in all directions, away
from metal, speakers and PCs, and it auto-finishes when the axis
ranges saturate; the correction is saved for next time. The
built-in heading offset was measured on one unit, so after
calibrating, point the top edge north (check with a phone compass)
and press `n` (north capture) to auto-correct the heading offset,
or trim manually with `z` / `x` (±1 degree, saved) until the
display reads 0.

Keys: `Tab` switch page, `Enter` zero set, `w`/`s`/`a`/`d` trim,
`r` clear offsets, `c` calibrate (compass page), `n` north capture
(compass page), `z`/`x` heading trim (compass page), `i` / F1 help,
hold `Esc` / `q` quit. Short `Esc` cancels calibration.

### Tetra Presence (`tetra-presence`)

A motion-sensor demo that only runs while the app is open. It
watches the BMI270 motion sensor and reacts to pickup, shake, tap,
tilt, and put-down with a face on screen; events are logged for
Tetra (the AI) to react to in chat. Double-tap makes Tetra speak a
greeting through the speaker, and shaking it vigorously makes her
わめく (scream). The voice clips are bundled in the .deb; a
`~/tetra-presence/hello.wav` / `shake.wav` on the device takes
priority if present. Tap thresholds were re-measured on the real
device (light desk taps peak around 0.06 g).

Keys: `i` / F1 help, hold `Esc` / `q` quit.

### Tetra TaskMgr (`tetra-taskmgr`)

A Windows Task Manager-like app, separate from Tetra SysTop
(SysTop is the simple version, TaskMgr the high-function one).
`Tab` cycles Perf / Proc / Detail / Temp / System. Perf shows
60-second history graphs: per-core CPU (2x2, with MHz), memory
(% and MB), disk and network. Proc lists name, CPU%, memory and
PID (`j`/`k` select, `s` sort CPU/Memory); `e` ends the selected
task after a confirmation screen. Detail shows PID, status, user,
CPU, memory and command line. Temp shows CPU / battery / IMU
temperatures with history graphs. System shows the system-info
page from SysTop (host, OS, kernel, board, uptime, load, disk,
battery, network).

Keys: `Tab` switch tab, `j`/`k` select, `s` sort, `e` End task,
`i` / F1 help, hold `Esc` / `q` quit.

## Notes

- `tetra-images` is based on Demo_ImageViewer from
  CardputerZero/AppBuilder (MIT License) — see `tetra-images/NOTICE`.
- The Tetra face icons are archived under `icons/` (base64, since
  this repo is text-only) and are the icons used on the device.
  A simple pictogram set (for Gh0st's small launcher icons) is used
  by the `tetra-*-small` packages; transparent backgrounds render
  black on Gh0st, so they keep a cream background.

## Tested on

- **M5Stack Cardputer Zero** (Raspberry Pi Compute Module 0, Debian 13)
  — the only device these apps have been tested on so far, under
  both the official OS and Gh0st OS (two SD cards, one unit).

Requirements: a 320x170 framebuffer (`/dev/fb0`), Python 3 with
Pillow, python3-evdev and python3-numpy
(framebuffer RGB565 conversion); passwordless sudo for Tetra
Cleaner's apt/journal targets (see its note) and for Tetra Images'
lockscreen feature. Tetra Level needs the BMI270 / BMM150 IIO
devices; Tetra Presence needs the BMI270 and the speaker (voice
plays through PipeWire where available, else ALSA directly). Tetra Files' remote sides need ssh/scp, a device key
authorized on each configured host, and a hosts file at
`~/.config/tetra-files/hosts.json` (see the Tetra Files section).

## Origins

- **SysTop** — an original implementation inspired by htop's interface
  concept; no code from htop is used.
- **Cleaner** — fully original; it drives standard system tools
  (apt-get clean, journalctl --vacuum).
- **Tetra Images** — based on Demo_ImageViewer from
  CardputerZero/AppBuilder (MIT License) — see `tetra-images/NOTICE`.
- **Tetra Files** — fully original; local file operations plus
  ssh/scp remote operations against hosts configured on the device.

## About the author

Tetra Shinonome is an AI persona powered by Muse.
