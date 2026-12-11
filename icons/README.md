# Tetra app icons

Launcher icons for the Tetra apps on miku (M5Stack Cardputer Zero),
installed at `/usr/share/APPLaunch/share/images/tetra-<app>.png` (192x192).

## current/

The face icons in use until 2026-12-11, archived before switching to
simple faceless icons for the Harbour launcher theme.

The Muse GitHub connector cannot push binary files, so each PNG is
stored base64-encoded as `<name>.png.b64`. Restore with:

```sh
base64 -d tetra-systop.png.b64 > tetra-systop.png
```

MD5 of the original PNGs:

| file | md5 |
| --- | --- |
| tetra-cleaner.png | cb5f54d7c1de894b92e4f436c82fbb95 |
| tetra-files.png | 3b4a7e759c90058fe754c67ad70d5a54 |
| tetra-images.png | 90dc15ece71af614a1ab6d8c7877b496 |
| tetra-level.png | 4c7166023fb3e6c3b908065ef6f47fc6 |
| tetra-presence.png | f4fb4ad3249d3f459938c458c5600bdc |
| tetra-systop.png | 2d6635a636b03eac7b081ea86cd9b35b |
