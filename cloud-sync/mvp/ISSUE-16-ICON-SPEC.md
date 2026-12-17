# Issue #16: 専用アプリアイコン仕様調査（調査のみ）

> **現行位置付け（PR #28 実装・`7466b9e` 本番反映済み）**: 本文書の仕様に基づき `glyph/` 3 点と `# ICON: gdrivesync` は実装・本番導入済みです。残る MONO テーマ実機確認は [Issue #16](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/16) で管理しています（全体索引：[UI・UX 設計体系](../docs/UI-UX.md)）。

## 1. 調査の目的と対象範囲

- **目的**: muOS 標準アプリケーション一覧（`muxapp`）で `GDriveSync` に専用アプリアイコンを表示するための仕様・画像サイズ・形式・配置先・命名規則およびテーマ独立性を調査する。
- **対象外**: アイコン画像のデザイン制作・バイナリ生成・本番アプリへの正式採用・OS/テーマ本体の変更は本タスクに含めない。

## 2. RG35XX H 実機で確認した現行仕様

### 2.1 `mux_launch.sh` ヘッダー仕様

現行の本番アプリ `/mnt/sdcard/MUOS/application/google-drive-sync-production/mux_launch.sh` では以下のヘッダーが定義されている。

```sh
#!/bin/sh
# HELP: Google Drive と手動で同期
# ICON: app
# GRID: GDriveSync
```

比較対象として実機上の他アプリでは以下のように設定されている。

| アプリ名 | `# ICON:` | `# GRID:` | アプリ同梱 `glyph/` 内ファイル |
| :--- | :--- | :--- | :--- |
| `google-drive-sync-production` | `app` | `GDriveSync` | （なし） |
| `Scrappy` | `logo_scrappy` | `Scrappy` | `glyph/logo_scrappy.svg` (4,853 B) |
| `Artie` | — | — | `glyph/artie.png` (189 B), `glyph/artie-logo.png` (954 B) |
| `BoxartBuddy` | — | — | `glyph/boxartbuddy.png` (2,060 B) |

### 2.2 フロントエンド (`libmuxcom.so` / `libmuxmod.so`) の解決機構

`/opt/muos/frontend/lib/libmuxcom.so` 内のシンボルおよび文字列から、以下の解決経路が確認された。

- アプリ用グリッド画像 (`get_app_grid_glyph`):
  - `%s/grid/%s/%s.%s`
  - `%s/grid/%s.%s`
- アプリ用グリフ画像 (`apply_app_glyph` / `apply_muxapp_glyph`):
  - `%s/%sglyph/%s/%s.svg`, `%s/%sglyph/%s/%s.png`
  - `%s/glyph/%s/%s.svg`, `%s/glyph/%s/%s.png`
  - `%s/glyph/%s.%s`（アプリディレクトリ直下の `glyph/<ICON>.{svg,png}` を参照する形式）
- メニューが `grid` モードか `list` モードかによって、テーマ側グリッド画像 (`catalogue/Application/grid/...`) と `glyph/` 側アイコンの優先順が切り替わる。

## 3. テーマ別の表示方式・サイズ・形式比較

### 3.1 `RETRO` テーマ（現在のアクティブテーマ: `CFG_THEME = RETRO`）

- 設定ファイル／配置先: `/mnt/sdcard/MUOS/theme/RETRO/catalogue/Application/grid/640x480/`
- 画面表示実績: Device Studio 実機確認（`s09-apps-menu.png`, `s10-gdrivesync-selected.png`）にて4列グリッド表示を確認済み。
- **実機収録画像の形式・サイズ**:
  - 形式: RGBA 8-bit PNG (`100x100` px)
  - 既存ファイル例: `app.png` (2,285 B, 灰色の3点アイコン), `default.png` (2,285 B, `app.png` と同容量), `logo_scrappy.png` (5,294 B), `archive.png` (2,893 B), `terminal.png` (3,359 B), `toolkit` 等
- **現在の問題**:
  - `GDriveSync` の `mux_launch.sh` が `# ICON: app` を指定しているため、`RETRO` テーマが内蔵する汎用 `app.png`（3点丸アイコン）がそのまま適用されている。

### 3.2 `MONO` テーマ

- 設定ファイル: `/mnt/sdcard/MUOS/theme/MONO/640x480/scheme/muxapp.ini`
  - `[grid]` セクションに `COLUMN_COUNT = 4`, `ROW_COUNT = 0` を定義
- テーマ同梱アイコンディレクトリ: `/mnt/sdcard/MUOS/theme/MONO/glyph/muxapp/`
  - `catalogue/Application/grid/` は存在せず、テーマ側 `glyph/muxapp/` には SVG ファイルを格納
  - `app.svg` (1,140 B): `width="80" height="80" viewBox="0 0 24 24"`, 単色パス (`fill="#000000"`) のベクター SVG（テーマエンジン側で単色着色・拡大縮小される形式）
  - 他にも `archive.svg`, `portmaster.svg`, `ppsspp.svg`, `retroarch.svg`, `task.svg`, `terminal.svg` 等を配置
- **挙動の差異**:
  - 現状の `# ICON: app` では `MONO` テーマ使用時にも汎用 `glyph/muxapp/app.svg`（立方体汎用アイコン）が使われる可能性が高い。

## 4. 命名規則・テーマ独立配置の可否

1. **固有識別子の採用（必須）**:
   - `# ICON: app` は両テーマが汎用プレースホルダーとして保持しているため衝突する。`Scrappy` (`# ICON: logo_scrappy`) の前例に倣い、`# ICON: gdrivesync` 等の固有識別子へ変更する必要がある。
2. **テーマ非依存でのアプリ内同梱 (`<AppDir>/glyph/`)**:
   - **同梱構成**:
     - `<AppDir>/glyph/gdrivesync.svg`: `MONO` 等の SVG ベーステーマやリスト表示向け（単色パス、`viewBox` 付きベクター推奨、例: `80x80` または正方形 `viewBox`）
     - `<AppDir>/glyph/gdrivesync.png`: PNG 参照テーマ向け（例: `100x100` RGBA PNG）
   - **制約と未確認点（要確認事項）**:
     - `RETRO` のような `catalogue/Application/grid/640x480/` を持つグリッド系テーマでは、テーマフォルダ内に `gdrivesync.png` が存在しない場合、テーマエンジンが「アプリ同梱の `glyph/gdrivesync.png` にフォールバックする」か「テーマの `default.png` を優先する」かの挙動差がある。
     - OS やテーマ本体（`/mnt/sdcard/MUOS/theme/RETRO/` 等）を変更しない方針を優先する場合、**まずアプリ ZIP 内に固有 `# ICON: gdrivesync` と `glyph/gdrivesync.{svg,png}` のみを同梱し、RETRO / MONO 両テーマでの実機描画結果を隔離アプリ＋Device Studio で検証する**手順が最も安全である。もし `RETRO` が `default.png` を強制する場合のみ、ユーザー所有ローカル環境側カタログまたはテーマ規約に沿った配置可否を別途判断する。

## 5. Issue #16 本実装時の要件案

- `mux_launch.sh`: `# ICON: app` -> `# ICON: gdrivesync`（`# GRID: GDriveSync` は維持）
- ZIP 配布物 (`build-zip.py`): `glyph/gdrivesync.svg`（単色SVG）および `glyph/gdrivesync.png`（`100x100` RGBA PNG）を同梱対象へ追加
- 検証手順: 本番 `google-drive-sync-production` に触れない隔離アプリで `RETRO`・`MONO` 両テーマ切り替え下のアプリ一覧画面を Device Studio で撮影確認する。

## 6. 格納素材・実装・検証記録

- **格納素材 (`cloud-sync/mvp/glyph/`)**:
  - `gdrivesync.svg` (331 B, SHA-256: `85c1f4f8484e7e1934388acc901caaec91d4378d423fbd6dfbb2e4fe7c97fb5f`, `80×80` `viewBox="0 0 100 100"` 単色 SVG)
  - `gdrivesync.png` (1,438 B, SHA-256: `16ef9f5d9918d347199bf3928e54b11d2fe98fb427a1743d5351c1780582cceb`, `100×100` 8-bit RGBA 透過 PNG)
  - `gdrivesync-color.svg` (333 B, SHA-256: `8e15002c03fc47628d4ff2b3b9d74f169a89e181f63620b69c3180a5dbdb7100`, `100×100` `viewBox="0 0 100 100"` `#34D399` SVG)
- **パッケージング**: `mux_launch.sh` を `# ICON: gdrivesync` へ更新し、`build-zip.py` で本番用・試験用 ZIP 両方に `glyph/` 配下3ファイルを同梱するように更新した。
- **実機描画確認**: RG35XX H 実機が `idle.sh` スクリーンセーバー待機中（`device-studio.py key` が `stale_screen`）のため、MONO・RETRO 両テーマでの Device Studio 実機表示検証は **未実施**。

