# JaTerm for Cardputer Zero (part of tetra-apps)

JaTerm — a Japanese terminal for the **M5Stack Cardputer Zero** ("miku"):
fbterm on the framebuffer + uim-skk (SKK input) with a key-repeat bridge,
launched as an app from the stock launcher, with a Tetra wallpaper
background.

Built 2026-12-10 following n602's JaTerm setup guide
(cardputerzero_jaterm_setup_keyrepeatv2.txt, fbterm + uim-skk), adapted
for user `krr`, plus the wallpaper / exit-fix extensions below.
Removed from the device the same day at the owner's request; this repo
keeps the code so it can be restored at any time.

## Layout

- `install.sh` — full setup (packages, locale, fonts, configs, scripts, launcher entry)
- `src/jaterm` — launcher wrapper: saves backlight level, stops the launcher's
  status-bar drawing, starts the key-repeat bridge, loads the M5 keymap,
  opens a free VT running `jaterm-inner`, then restores everything on exit
  (framebuffer cleared to black, backlight restored, wake key tap)
- `src/jaterm-inner` — runs on the VT: writes the wallpaper to /dev/fb0,
  sets `FBTERM_BACKGROUND_IMAGE=1`, execs `fbterm -- uim-fep -u skk`
- `src/cardputer-keyrepeat.py` — uinput bridge: the tca8418 keyboard has no
  EV_REP, so this grabs the device and synthesizes repeats
  (DELAY 0.30 s, INTERVAL 0.04 s, tunable at the top of the file)
- `config/fbtermrc` — JetBrains Mono + Noto Sans CJK, font-size 12
- `config/uim` — SKK with SKK-JISYO.L; Ctrl+j / Ctrl+Space toggles Japanese
- `config/jaterm.desktop` — launcher registration
- `wallpaper/make_wallpaper.py` — builds `wallpaper-bg.rgb565` (320x170
  RGB565) from the launcher lockscreen image: aspect crop, no stretch,
  black blended in (fbterm has no transparency setting)
- `wallpaper/wallpaper-bg.png`, `icon/tetra-jaterm.png` — binary assets
  (kept locally, not in this snapshot)

## Usage

- Launch **JaTerm** from the launcher
- Ctrl+j (or Ctrl+Space): Japanese mode; `l` or Ctrl+j: back to Latin
- SKK: capitalize the stem's first letter, Space converts
  (e.g. `Nihongo` → 日本語), Enter confirms, Ctrl+g cancels
- `exit` returns to the launcher

## Measured footprint (device, 2026-12-10)

RSS while running: fbterm 8.5 MB, uim-fep 5.0 MB, uim-helper-server
1.6 MB, key-repeat bridge (python3) 20.4 MB — about 35 MB total, all
freed on exit. Note: installing uim also autostarts a resident
`uim-toolbar` (~10 MB) in the desktop session.

## Known issues

- **Auto-lock after long sessions**: while JaTerm runs on its own VT, the
  launcher counts the time as idle (its session is not in front). After
  roughly 60 s it turns the backlight off and locks; on exit you land on
  a dark screen and wake to the lock screen. Feeding it input does not
  help (tried: ungrabbed bridge so physical keys stay visible — no
  change). A real fix would need a terminal that draws inside the
  launcher session without a VT switch (e.g. zeroterm-style); not done.
- The wrapper's exit path clears the framebuffer to black so the
  wallpaper does not linger in the strips the launcher does not repaint.
- `killall -STOP/-CONT M5CardputerZero-APPLaunch` in the wrapper appears
  to be a no-op (process name truncation); harmless in practice.
