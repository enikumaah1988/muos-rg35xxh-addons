# 独自日本語翻訳の差分管理（muOS Supernova）

RG35XX H / muOS Supernova 2612 Release 2 向けの非破壊的な日本語翻訳差分パッチおよび再適用スクリプトです。

## 管理ファイル

| ファイル | 役割 |
|---|---|
| [japanese_override_diff.json](japanese_override_diff.json) | 旧環境由来の確定差分（既存キー更新 215 件＋実表示欠落キー補完 16 件、計 231 キー）。各項目に基準日本語訳 (`expected_jp`) と基準英語原文 (`expected_en`) を保持 |
| [apply_japanese_patch.py](apply_japanese_patch.py) | 競合・原文変更を検知する冪等パッチスクリプト（`--check` / 適用 / `--restore`） |
| [test_apply_japanese_patch.py](test_apply_japanese_patch.py) | 適用・冪等性・日英競合停止・バックアップ復旧の単体テスト |

## 設計方針

- 標準の `Japanese.json` を全面上書きせず、OS 標準キーおよび構造を維持したまま確定差分のみを適用します。
- 適用時には `Japanese.json` だけでなく同ディレクトリの `English.json` も照合し、**既存日本語訳の変更・英語原文の変更・キー削除・追加対象キーの別訳採用・プレースホルダー不整合を検出した場合は適用を停止**します。
- 強制上書きは通常運用の前提とせず、競合時は停止して差分確認後に基準定義を見直します。

## 使用手順（OS 更新後の再適用を含む）

1. 事前検査（実機ファイルは変更しません）:

```sh
python3 /tmp/apply_japanese_patch.py --check \
  --target /opt/muos/share/language/Japanese.json \
  --english /opt/muos/share/language/English.json
```

2. 競合 0 件を確認して適用（明示パスへバックアップを作成）:

```sh
python3 /tmp/apply_japanese_patch.py \
  --target /opt/muos/share/language/Japanese.json \
  --english /opt/muos/share/language/English.json \
  --backup /tmp/Japanese.json.pre-patch.bak
```

※バックアップを PC 側へ退避・保全する場合は `adb pull` でローカル管理領域へ保存してください。

3. 原状復帰（問題発生時）:

```sh
python3 /tmp/apply_japanese_patch.py \
  --target /opt/muos/share/language/Japanese.json \
  --restore /tmp/Japanese.json.pre-patch.bak
```
