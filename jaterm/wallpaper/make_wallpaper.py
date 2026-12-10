#!/usr/bin/env python3
"""Build the JaTerm fbterm background for the Cardputer Zero.

Input : the launcher lockscreen image (320x150 PNG,
        /usr/share/APPLaunch/share/images/lockscreen.png on the device)
Output: wallpaper-bg.png     (320x170, pre-darkened)
        wallpaper-bg.rgb565  (raw framebuffer image, 108800 bytes)

The picture is center-cropped to the screen aspect (no stretching, no
black bars): a 282x150 window of the source is scaled to 320x170, then
blended with black (default 68%) so terminal text stays readable.
fbterm has no transparency setting, so the darkening is baked in.
"""
import struct
import sys

from PIL import Image

SRC = sys.argv[1] if len(sys.argv) > 1 else "lockscreen.png"
DARKEN = float(sys.argv[2]) if len(sys.argv) > 2 else 0.68
CROP_X, CROP_W = 28, 282  # window inside the 320x150 source

src = Image.open(SRC).convert("RGB")
img = src.crop((CROP_X, 0, CROP_X + CROP_W, src.size[1])).resize((320, 170), Image.LANCZOS)
img = Image.blend(img, Image.new("RGB", (320, 170), (0, 0, 0)), DARKEN)
img.save("wallpaper-bg.png")

px = img.load()
buf = bytearray()
for y in range(170):
    for x in range(320):
        r, g, b = px[x, y]
        buf += struct.pack("<H", ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3))
open("wallpaper-bg.rgb565", "wb").write(buf)
print("wrote wallpaper-bg.png and wallpaper-bg.rgb565", len(buf))
