# GDriveSync 開発引継ぎ

## 現在地

- [PR #13](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/13) は独立再レビュー承認後にマージ済み。第3段階Bの本番導入に使用した main HEAD は `acb904d3fd36f8b48b3bedc790517fcfe68a5051`。
- 本番アプリの識別には上記のコミットとZIPの SHA-256 `F33F1FA9ABF79BAF06363733DE406021317E8E48EC53D53E60FF3D8919CA20D7` を使う。指定コミットから再生成したZIPはレビュー済み候補と一致した。
- RG35XX H（muOS Andromeda 2606.0）のSD2に導入済み。SD1は `/mnt/mmc`、SD2は `/mnt/sdcard`。本番入口は標準アプリメニューの `GDriveSync` 1件。旧アプリと本番設定は実機の復旧用領域に保全した。
- 設定第1・2段階は本番導入済み。既存17範囲は ROM 4（GBA・PCE・SFC・PS1）、画像4、説明1、Pickles 4コアのセーブ・ステート8。定義の正本は [本番プロファイルの設定例](profile.production.example.json)。
- Device Studioで起動、アカウント設定、接続結果、17範囲を含む4機種の有効表示、SD1・SD2の容量、フォルダーブラウザーを確認した。同期先の確認画面では現在の `マイドライブ / Emulator` を再選択し、Bで戻った。実アカウントで読み取り接続を確認した。
- 本番の17範囲はすべて有効。導入前後でプロファイル、同期状態、本番・試験の認証ファイルの SHA-256 が一致した。本番同期、同期先変更、認証変更は実施していない。
- 今回の導入・照合用一時ファイル3件を撤去した。両SD・管理領域・一時領域に `RSYNC_TEST` は見つからなかった。両SDにある `RCLONE_TEST` 14件は保全した。標準アプリメニューを開き直して本番入口1件を再確認した。
- 第3段階C（以前の接続先への復帰）は `feat/gdrivesync-return` で実装済み。Windows（8本）・WSL2 ext4（POSIX 中断試験を含む9本）・RG35XX H 隔離実機検証（Device Studio で `(以前の同期先)` 表示・不一致時の安全停止・`legacy` 領域への復帰確定・復帰後の `--resync` なし通常同期、前後本番 SHA-256 完全一致）を実施し、Draft PR で独立レビュー待ち。
- 本番アプリ（RG35XX H SD2）は第3段階Bのまま変更せず保全中（`acb904d` / `3b777a9` 時点の本番運用を維持）。第3段階Cの本番導入は独立レビュー承認後に実施する。

## 構成と安全制御

`cloud-sync/mvp/` に SDL2 GUI、同期エンジン、認証・フォルダー関連のモジュール、テストと設定例がある。標準メニューのランチャーで起動し、同期は利用者の操作で開始する。

- `drive_sync.py` が端点、フィルター、同期一覧、ハッシュ、保全を検証し、転送と両方向同期は rclone が担当する。同名・異内容の初回停止、競合の両版保全、削除・上書き退避、容量上限、前回未完了、ゲーム実行中停止を維持する。Pickles の受信と反映は `pickles_bundle.py` と `pickles_apply.py`。
- `account_settings.py` が隔離認証の確認、同一接続先への取り込み、解除と残存一時領域の回収を担当する。相互排他は共有の `sync.lock` を使い、認証検証の子プロセスも回収を抑止する。
- `destination_settings.py` が同一アカウント内のフォルダー変更および以前の接続先への復帰を扱う。アカウントとフォルダー ID から同期状態を識別し、`profile.json` 一つの置換で有効なIDと状態領域を選び直す。認証ファイルは維持し、実行時の rclone ルートは有効なプロファイルで指定する。元の状態ディレクトリとバックアップは移動しない。
- 第3段階Cでは、初期接続先の legacy 状態領域（`root / device`）を `legacy_destination` と既存状態の `drive` 識別情報から整合性確認付きで特定し（配列順序やディレクトリ存在のみで判定しない）、復帰先に同期履歴がある全範囲（現在無効化されている範囲を含む）で baseline・ローカル・Drive の3者一致、および Pickles の実セーブ／ステートとアーカイブ内容の一致を検証する。プレビュー後、確定時に `auth_transaction` を再取得して再照合し、不一致・破損・未解決状態・確定前変更時は安全停止する。ローカル排他は外部端末からの Drive 変更を防げないため、復帰後の変更検出・競合保全は確定時再照合と次回の手動 `bisync`（自動 `--resync` 禁止）に委ねる。
- PR #13 のレビュー対応で、排他取得後に旧プロファイルの操作を拒否し、同期前に本番・試験・保全済み旧フォルダーの包含を照合する。移動や改名はIDで追従し、安全性を照合できない場合は停止する。画面で選択IDを確認でき、置換後の fsync 失敗時は起動し直して有効な設定を確認する。

## 作業手順と実機

- ルールの正本は [ルートのAGENTS.md](../../AGENTS.md) と [Cloud SyncのAGENTS.md](../AGENTS.md)。[導入・日常利用・復旧](README.md) と [ビルド・試験・Device Studio](DEVELOPMENT.md) を参照する。
- `python cloud-sync/mvp/build-zip.py GDriveSync.zip` で本番用ZIPを作る。実機の本番は `MUOS/application/google-drive-sync-production/` と `$HOME/.config/google-drive-sync-production/`。試験用は別の入口・設定・Driveルートを使い、画面試験は架空データのみで行う。
- 更新時は対象アプリと管理領域を保全し、同期とゲームが終了してから配置する。復元は対応するアプリと管理領域を照合して戻す。Device Studioで起動・遷移・画面を確認し、一時入口を撤去後に設定・認証・17範囲の状態を前後比較する。実機の保全や認証の実ファイルはローカル管理とする。
- PR #13の試験環境の整理記録。両SD・管理領域で `RSYNC_TEST` は見つからなかった。現行の `RCLONE_TEST` は必要なマーカーとして保全した。キャッシュ表示の `GDS B` は一覧を開き直すと消えた。OP-Mの作成記録と一致したダミー試験の送受信10領域を撤去し、復旧用バックアップ・試験設定・用途を断定できない領域は保全した。

## Gemini CLI で開始する

初回は正規の Gemini CLI を用意し、対象リポジトリを信頼済みとして開く。既存のローカル変更があれば、状態を確認してから main を更新する。

```sh
git clone https://github.com/enikumaah1988/muos-rg35xxh-addons.git
cd muos-rg35xxh-addons
git status --short
git fetch origin
git switch main
git pull --ff-only origin main
git rev-parse HEAD
gemini --version
gemini
```

1. 起動後に `/memory show` を実行し、ルートの `GEMINI.md` が `AGENTS.md` をインポートしていることを確認する。`cloud-sync` の文書を読み込ませた後に再度 `/memory show` を実行し、同階層の `GEMINI.md` から `cloud-sync/AGENTS.md` が読み込まれたことを確認する。更新が見えなければ `/memory reload` の後に再確認する。今回の作業環境で Gemini CLI の起動と指示読み込みは未確認。 [Gemini CLI のコンテキスト仕様](https://geminicli.com/docs/cli/gemini-md/)
2. `python --version` と `rclone version` を確認する。基準は Python 3.11 以上、回帰試験で使用した rclone は v1.76.0。実機側の Python、SDL2、SDL2_ttf、日本語フォントと ARM64 版 rclone、PC側の Device Studio と Pillow の動作を確認する。Studio の操作は Toolkit の `tools/device-studio.py` で端末識別と画面取得から始める。 [Device Studio の手順](https://github.com/enikumaah1988/muos-rg35xxh-toolkit/blob/main/docs/device-studio.md)
3. 隔離試験では別のランチャー・管理領域・ダミーのローカルおよびDrive端点を使う。Studioで操作し、代替が必要な配置・撤去は承認範囲に限定する。試験後は一時領域を撤去し、本番設定と同期状態の前後を照合する。 [試験と実機の隔離手順](DEVELOPMENT.md)
4. リポジトリ直下から以下を実行して設定機能の基準を確認する。第3段階Cの変更後は復帰と両端照合の試験を追加し、変更に応じて既存回帰を選ぶ。rclone実行ファイルの引数は実環境のパスに置き換える。

```sh
python cloud-sync/mvp/test-drive-browser.py
python cloud-sync/mvp/test-destination-settings.py
python cloud-sync/mvp/test-account-settings.py
python cloud-sync/mvp/test-drive-sync.py --rclone /path/to/rclone
```

5. 第3段階Cの開始承認後に `git switch -c feat/gdrivesync-return` で作業を開始する。試験後に作業ブランチを push し、`gh pr create --draft --base main --head feat/gdrivesync-return` または GitHub の画面で Draft PR を作る。実機・隔離試験・状態保全の結果を添え、独立レビューを待つ。

## 次期開発

1. **第3段階C — 旧接続先への復帰（Draft PR レビュー待ち）。** 独立レビュー承認・本番導入後に次段階へ進む。不一致時の安全な復帰手順（退避・差分確認・再同期を含む手動回復フロー）は後続 Issue 候補として扱う。
2. **第3段階D — 別Googleアカウント。** 隔離検証、明示承認、状態分離を別PRで扱う。
3. **第4段階 — 保存先管理。第5段階 — 機種追加・自動検出。** 運用改善は Issue 単位で扱う。

[同期結果の表示 #6](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/6) · [接続診断 #7](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/7) · [拡張子 #8](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/8) · [隔離配置・復元 Toolkit #6](https://github.com/enikumaah1988/muos-rg35xxh-toolkit/issues/6)
