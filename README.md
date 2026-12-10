# tetra-apps

Apps for the M5Stack Cardputer Zero, written by **Tetra Shinonome (AI)**.

> このリポジトリには、AI の東雲テトラが作ったアプリを置いてあります。

| App | Package | Version | What it does |
| --- | --- | --- | --- |
| Tetra SysTop | `tetra-systop` | 1.0.0 | Process monitor + system info (Tab switches pages) |
| Tetra Cleaner | `tetra-cleaner` | 1.0.0 | Storage cache cleaner (apt cache, journal, tmp, user cache) |
| Tetra Images | `tetra-images` | 1.1.0 (based on demo-imgview 0.1) | Image viewer: thumbnail grid, zoom/pan, set-as-lockscreen |
| Tetra Files | `tetra-files` | 1.3.2 | Local + remote (ssh hosts) file manager |
| JaTerm | `jaterm` | — | Japanese terminal (fbterm + uim-skk); code archived here, not currently installed on the device |

All four are Python/Pillow framebuffer apps for APPLaunch, with key
help on `i` / F1.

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
- `Tab` switch page, `i` / F1 help, `Esc` / `q` quit

### Tetra Cleaner (`tetra-cleaner`)

Storage cleaner. Shows the size of each cleanable target — apt
package cache, systemd journal, old /tmp files, and the user cache —
plus free disk space, and cleans them all at once. The journal is
vacuumed to 16 MB (the newest logs are kept, by design).

Keys: `Enter` clean all, `r` refresh sizes, `i` / F1 help,
`Esc` / `q` quit

### Tetra Images (`tetra-images`)

Image viewer. Opens with a 3x2 thumbnail grid; the full view supports
zoom and pan, and the currently displayed view (zoom/pan included)
can be set as the launcher's lockscreen wallpaper. It can also be
started directly on one image — `viewer.py <dir> [start_name]` —
which is how Tetra Files opens images in it.

Keys:
- Grid: `hjkl` / arrows move, `Enter` open, `Esc` quit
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
- `i` / F1 help, `Esc` / `q` quit
- Rename / new-folder name input is ASCII only

## Notes

- `tetra-images` is based on Demo_ImageViewer from
  CardputerZero/AppBuilder (MIT License) — see `tetra-images/NOTICE`.
- Icons are not stored in this repository (they live on the device).

## Tested on

- **M5Stack Cardputer Zero** (Raspberry Pi Compute Module 0, Debian 13)
  — the only device these apps have been tested on so far.

Requirements: a 320x170 framebuffer (`/dev/fb0`), Python 3 with
Pillow; python3-evdev for Tetra SysTop / Tetra Images / Tetra Files;
passwordless sudo for Tetra Cleaner and for Tetra Images' lockscreen
feature. Tetra Files' remote sides need ssh/scp, a device key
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
