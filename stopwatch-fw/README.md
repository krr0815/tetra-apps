# StopWatch テトラカスタムファームウェア

M5Stack StopWatch（Muse Gadget SDK）用のテトラカスタムファームウェア。tetra-apps リポジトリ内の保管フォルダ。
ベース: [meta/muse-gadget-sdk](https://github.com/meta/muse-gadget-sdk) `esp32/` の StopWatch ボードプロファイル + ESP-IDF v6.0.3。

## v0.9 (2026-12-30) — 現在ウォッチで動作中の版

- リアルタイム音声通話 OK（黄ボタン長押しで発話）
- アバター同期 OK：Muse 本体のアバター（上半身テトラ）を表示、白背景、**352×352** で保持（保存サイズ 247,824 バイト）
- 表示位置：画面いっぱい（466 キャンバス）、頭が見切れないよう上端クランプ済み
- アニメーション（瞬き・クリップ再生）は未対応。静止画のみ
- 既知の仕様：音声にパキパキというノイズが混じる（Gadget SDK の ADPCM コーデック起因、実測で確認済み）

### ローカルパッチ（`patches/tetra-v0.9.patch`、SDK 本体への差分）

1. `esp32/main/avatar_sync.c` — アバター同期ワーカーの内部 RAM ゲートを 48K → 32K に緩和（実機は待機時 ~45K しか空いておらず、標準では同期が一切動かなかった）
2. `esp32/main/avatar_webp.h` — WebP デコードの PSRAM 予約を 1MiB → 512KiB に緩和（同上、デコードがメモリ不足で失敗していた）
3. `esp32/main/avatar_webp.h` — デコード最大辺 `AVATAR_WEBP_MAX_EDGE` を 466 → 352 に変更（ウォッチ内の画像サイズ削減）
4. `esp32/components/muse/boards/board_m5stack_stopwatch.c` — `.avatar_px = LCD_RES`（466）を追加し、アバターを画面いっぱいに表示
5. `esp32/components/muse/muse_ui.c` — キャンバスの上端クランプ（下端アンカー配置で大きなキャンバスが画面上にはみ出す問題の修正）

### ビルド設定

`sdkconfig.defaults` + ボード標準 overlay（stopwatch / realtime-voice / cjk）に `config/avatar-sync-only.fragment` を追加：

- `CONFIG_MUSE_AVATAR_SYNC=y`
- `CONFIG_MUSE_PIXEL_AVATAR=y`
- WHITE_MATTE は無効（466 で有効化すると常駐 ~1.1MB で PSRAM が枯渇し、音声認識に入れなくなったため不採用）
- ANIMATIONS は無効

### ファームウェア（`firmware/`、base64 形式）

復元: `cat muse-gadget.bin.b64.part* | base64 -d > muse-gadget.bin`（分割保存のため）、他は `base64 -d <ファイル>.b64 > <ファイル>`。ハッシュは `firmware/SHA256SUMS.txt`。

- muse-gadget.bin SHA256: `ddbee7d5be8e5e72cb3854b41450a2636652095aa99613071bd559d683d576d1`

書き込み（esptool、ESP32-S3、設定・ペアリングは消えない。erase-flash はしないこと）:

```
esptool --chip esp32s3 -p <PORT> -b 921600 write-flash --flash-mode dio --flash-size keep --flash-freq 80m \
  0x0 bootloader.bin 0x10000 partition-table.bin 0x1d000 ota_data_initial.bin 0x20000 muse-gadget.bin
```

Produced/directed by Yuckey. SDK 本体は Meta のライセンス（Apache-2.0）に従います。
