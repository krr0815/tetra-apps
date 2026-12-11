#!/bin/bash
# JaTerm installer for M5Stack Cardputer Zero (Debian, user: your login user)
# Based on the JaTerm setup guide (fbterm + uim-skk, key-repeat v2) by n602,
# adapted for the login user and extended with the fbterm wallpaper background.
# Run on the device as your login user (passwordless sudo assumed).
set -e
cd "$(dirname "$0")"

# 1. Packages and Japanese locale
sudo apt-get update
DEBIAN_FRONTEND=noninteractive sudo apt-get install -y \
    fbterm uim-fep uim-skk skkdic locales python3-evdev
sudo sed -i 's/# ja_JP.UTF-8 UTF-8/ja_JP.UTF-8 UTF-8/' /etc/locale.gen
sudo locale-gen ja_JP.UTF-8

# 2. Permissions and uinput module (fbterm capability, key-repeat bridge)
sudo gpasswd -a "$USER" video || true
sudo gpasswd -a "$USER" input || true
sudo setcap 'cap_sys_tty_config+ep' /usr/bin/fbterm
sudo modprobe uinput
echo uinput | sudo tee /etc/modules-load.d/uinput.conf > /dev/null

# 3. Fonts: reuse the launcher's bundled Noto Sans CJK / JetBrains Mono
sudo mkdir -p /usr/local/share/fonts/cardputer
sudo ln -sf /usr/share/APPLaunch/share/font/NotoSansCJK-Regular.ttc /usr/local/share/fonts/cardputer/
sudo ln -sf /usr/share/APPLaunch/share/font/JetBrainsMono-Regular.ttf /usr/local/share/fonts/cardputer/
sudo fc-cache -f > /dev/null 2>&1 || true

# 4. User configs
cp config/fbtermrc ~/.fbtermrc
cp config/uim ~/.uim
grep -q 'fbterm(極小画面)' ~/.bashrc || cat >> ~/.bashrc << 'BCEOF'

# fbterm(極小画面)起動時のみプロンプトを短縮する
if [ "$TERM" = "fbterm" ]; then
    PS1='\[\033[01;32m\]\W\[\033[00m\]\$ '
fi
BCEOF

# 5. Scripts and wallpaper data
sudo install -m 755 src/cardputer-keyrepeat.py /usr/local/bin/cardputer-keyrepeat.py
sudo install -m 755 src/jaterm-inner /usr/local/bin/jaterm-inner
sudo install -m 755 src/jaterm /usr/local/bin/jaterm
sudo mkdir -p /usr/local/share/jaterm
# Build wallpaper-bg.rgb565 first (see wallpaper/make_wallpaper.py), then:
sudo install -m 644 wallpaper/wallpaper-bg.rgb565 /usr/local/share/jaterm/wallpaper-bg.rgb565

# 6. Icon and launcher entry
sudo install -m 644 icon/tetra-jaterm.png /usr/share/APPLaunch/share/images/tetra-jaterm.png
sudo install -m 644 config/jaterm.desktop /usr/share/APPLaunch/applications/jaterm.desktop

echo "JaTerm installed. The launcher icon appears after a launcher restart or reboot."
