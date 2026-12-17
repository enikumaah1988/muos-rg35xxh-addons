# GDriveSync（ADD-01）導入・運用・復旧リファレンス

本書は、**配布用ユーザー説明書**（[mvp/README.md](../mvp/README.md)、`GDriveSync.zip` 同梱）と区別される、開発者・運用者向けの本番ビルド・安全更新・前後保全照合・ロールバック・障害復旧手順の要約です。

---

## 1. 配布用文書と開発・運用文書の棲み分け

| 文書 | 用途 | 配布 ZIP 同梱 | 記載範囲 |
|---|---|---|---|
| [../mvp/README.md](../mvp/README.md) | 実機利用者向けマニュアル | **同梱する**（`build-zip.py`） | 初回導入、Google Drive 設定、日常手動同期、受信データ反映、利用者レベルの復旧案内 |
| 本書（`OPERATIONS-AND-RECOVERY.md`） | 開発者・運用担当者向け運用手順 | 同梱しない | ZIP ビルド検証、事前保全、Device Studio 制限下の ADB 配置手順、非再起動ロールバック、技術復旧確認 |

---

## 2. 本番配布 ZIP のビルドと事前安全確認

### ZIP 生成と事前照合
```sh
python cloud-sync/mvp/build-zip.py GDriveSync.zip
```
1. 生成元 `main` HEAD・Git Tree SHA・製品コードと実機受入合格版の同一性を確認する。
2. ZIP 収録一覧（現行 18 ファイル・`google-drive-sync-production/` プレフィックス・`mux_launch.sh` 権限 `0o100755`）および全体の SHA-256 を記録し、試験用入口（`google-drive-sync/` 等）や設定実データが混入していないことを確認する。

### 実機更新前の事前確認（読み取り専用）
- RG35XX H の USB/ADB 接続、Device Studio の安全状態（`identify` / `inspect-recovery`）、現在画面、スリープ・スクリーンセーバー状態を確認する。
- `drive_*` / `rclone` / `pickles` / エミュレータ（RetroArch 等）が非稼働であることを確認する。
- 試験用一時領域（`google-drive-sync/`, `.config/google-drive-sync/`, 試験用ダミーフォルダ）がすべて撤去済みであることを確認する。

---

## 3. 本番保全・配置・前後照合手順（AP-07 / AP-12 確立手順）

1. **非上書きバックアップの作成**:
   - 過去の世代バックアップ（例：`.gds-production-before-a72503a`, `0b2a262`, `7ca10710`, `7466b9e`）を上書きせず、新規ディレクトリ（`.gds-production-before-<tag>/`）を作成する。
   - `/mnt/sdcard/MUOS/application/google-drive-sync-production/` と `/root/.config/google-drive-sync-production/` を `cp -a`（権限・タイムスタンプ保持：`0o700` / `rclone.conf` `0o600`）でコピーし、全ファイルの SHA-256・サイズ・権限を記録する（`before-manifest.json` をローカル保管、認証情報は非出力）。
2. **アプリ本体の更新配置**:
   - Device Studio が本番インストールに未対応の間は、利用者の個別承認（対象パス・操作内容・復元手順の提示）を得たうえで直接 ADB によりステージング展開し、**アプリ本体（`/mnt/sdcard/MUOS/application/google-drive-sync-production/`）のみ**を更新する。
   - `/root/.config/google-drive-sync-production/` は一切上書き・初期化せず、配置後直ちに全 18 ファイルの ZIP SHA-256 一致、`mux_launch.sh` 実行権限、ステージング削除、管理領域ファイル無変更を照合する。
3. **非破壊の動作確認**:
   - Device Studio が読み取り専用の場合は「利用者による物理ボタン操作 ＋ Studio 読み取り専用撮影」により、起動・本番識別・設定/履歴継承・各画面表示・通常終了・単体再起動を確認する（本番同期・接続診断・設定変更は行わない）。
4. **配置後照合 (`after-manifest.json`)**:
   - 本番アプリ・本番管理領域・テーマ（`RETRO` 等）・電源設定・一般設定・Catalogue・残存プロセスを確認し、意図しない差分がないことを確定する。

---

## 4. ロールバック・障害復旧手順

### アップデート異常時のロールバック（再起動不要）
1. `drive_*` / `rclone` / `pickles` プロセスが非稼働であることを確認する。
2. OS・フロントエンドを再起動せず、該当世代の保全先（例：`/mnt/sdcard/.gds-production-before-7466b9e/google-drive-sync-production/`、必要時は `/root/.gds-production-before-7466b9e/google-drive-sync-production/`）から `cp -a` で書き戻す。
3. `before-manifest.json` と全件 SHA-256・権限（管理領域 `0o700`・`rclone.conf` `0o600`）の一致を再照合し、`muxapp` から単体起動を確認する。

### 日常同期トラブル発生時の原則
- **調査原則**: 異常時はまず読み取り専用で `sync-status.json`, `result.json`, `pending.json`, `baseline.json`, `sync.lock` 等を確認し、**無断で `rclone --resync`、管理ファイル削除、`baseline.json` 削除を行わない**。
- **事象別対処（詳細は [../mvp/README.md#復旧](../mvp/README.md#復旧)）**:
  - **削除・上書き退避**: 結果画面の端末 `backups/<処理ID>` または Drive `backups/<端末ID>/<処理ID>` を確認し、別媒体保全後に手動復元。
  - **ファイル競合（`.gds-conflictN` / `delete-edit.json`）**: 結果詳細の `conflict-archive` / 保全先に基づき採用版を決定し、両端の元ファイル名・内容を一致させてから再同期（`delete-edit.json` 時は編集版を両端の元の名前へ戻す）。
  - **Pickles 反映待ち・中断**: 受信データは `pickles-received.json` で保護されるため、GUI の「反映待ちを確認」から照合反映する。反映中断時は次回反映/同期で保全版から復元される。
  - **共有コア・保存先の競合停止**: `データ選択` で同一コア/保存先を使用する対象機種の ON/OFF 設定を確認し、非検証/競合側を整理してから再開する。
