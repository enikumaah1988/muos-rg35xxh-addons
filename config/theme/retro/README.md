# RETRO テーマ Supernova 互換最小差分（`#68`）

RG35XX H / muOS Supernova 2612 Release 2 上で、`RETRO` テーマの既存デザイン（4色スクエア・左時計・透過ヘッダー・タイトル非表示・コンテンツ配置）を維持したまま、全画面でヘッダー右側のステータスアイコン幅・高さ・位置を統一するための最小パッチと検証スクリプトです。

## 管理範囲

- テーマ本体（185 ファイル全体、壁紙、SVG、第三者素材）はリポジトリに格納しません。
- `MONO` テーマ、本体共通設定、壁紙、SVG は変更対象外です。
- 管理対象は `/mnt/sdcard/MUOS/theme/RETRO/scheme/global.ini` の `[glyph]` へ `HEADER = 26` を 1 行追加する差分のみです。

## 管理ファイル

| ファイル | 役割 |
|---|---|
| [apply_retro_patch.py](apply_retro_patch.py) | `global.ini` の `[glyph]` セクションに `HEADER = 26` を冪等追加するスクリプト（`--check` / 適用 / `--restore`） |
| [test_apply_retro_patch.py](test_apply_retro_patch.py) | 単一行差分・冪等性・既存別値競合停止・CRLF 保持・復旧の単体テスト |

## 競合・安全ポリシー

- `[glyph]` セクションが欠落している場合、または将来のテーマ更新で既に `HEADER` が `26` 以外の別値に設定されていた場合は、**無断上書きせず適用を停止（終了コード `2`）**します。

## 使用手順

1. 事前確認（実機ファイルは変更しません）:

```sh
python3 /tmp/apply_retro_patch.py --check \
  --target /mnt/sdcard/MUOS/theme/RETRO/scheme/global.ini
```

2. 適用（事前バックアップを作成）:

```sh
python3 /tmp/apply_retro_patch.py \
  --target /mnt/sdcard/MUOS/theme/RETRO/scheme/global.ini \
  --backup /tmp/global.ini.pre-retro-patch.bak
```

※バックアップを PC 側へ退避・保全する場合は `adb pull` でローカル管理領域へ保存してください。

3. 原状復帰:

```sh
python3 /tmp/apply_retro_patch.py \
  --target /mnt/sdcard/MUOS/theme/RETRO/scheme/global.ini \
  --restore /tmp/global.ini.pre-retro-patch.bak
```
