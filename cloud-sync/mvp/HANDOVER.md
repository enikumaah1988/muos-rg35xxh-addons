# GDriveSync 開発引継ぎ

## 現在地

- 第3段階A（フォルダー参照）を本番導入済み。第3段階Bの同期先変更・状態分離は [Draft PR #13](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/13) で独立再レビュー待ち。
- 設定第1・2段階は本番導入済み。既存17範囲は ROM 4（GBA・PCE・SFC・PS1）、画像4、説明1、Pickles 4コアのセーブ・ステート8。定義の正本は [本番プロファイルの設定例](profile.production.example.json)。
- マージ後に追記する欄。main HEAD — 未記録。第3段階Bの本番導入 — 未実施。引継ぎ確定 — 独立再レビュー・承認待ち。

## 構成と安全制御

`cloud-sync/mvp/` に SDL2 GUI、同期エンジン、認証・フォルダー関連のモジュール、テストと設定例がある。標準メニューのランチャーで起動し、同期は利用者の操作で開始する。

- `drive_sync.py` が端点、フィルター、同期一覧、ハッシュ、保全を検証し、転送と両方向同期は rclone が担当する。同名・異内容の初回停止、競合の両版保全、削除・上書き退避、容量上限、前回未完了、ゲーム実行中停止を維持する。Pickles の受信と反映は `pickles_bundle.py` と `pickles_apply.py`。
- `account_settings.py` が隔離認証の確認、同一接続先への取り込み、解除と残存一時領域の回収を担当する。相互排他は共有の `sync.lock` を使い、認証検証の子プロセスも回収を抑止する。
- `destination_settings.py` が同一アカウント内のフォルダー変更を扱う。アカウントとフォルダー ID から同期状態を識別し、`profile.json` 一つの置換で有効なIDと状態領域を選び直す。認証ファイルは維持し、実行時の rclone ルートは有効なプロファイルで指定する。元の状態ディレクトリとバックアップは移動しない。
- PR #13 のレビュー対応で、排他取得後に旧プロファイルの操作を拒否し、同期前に本番・試験・保全済み旧フォルダーの包含を照合する。移動や改名はIDで追従し、安全性を照合できない場合は停止する。画面で選択IDを確認でき、置換後の fsync 失敗時は起動し直して有効な設定を確認する。

## 作業手順と実機

- ルールの正本は [ルートのAGENTS.md](../../AGENTS.md) と [Cloud SyncのAGENTS.md](../AGENTS.md)。[導入・日常利用・復旧](README.md) と [ビルド・試験・Device Studio](DEVELOPMENT.md) を参照する。
- `python cloud-sync/mvp/build-zip.py GDriveSync.zip` で本番用ZIPを作る。実機の本番は `MUOS/application/google-drive-sync-production/` と `$HOME/.config/google-drive-sync-production/`。試験用は別の入口・設定・Driveルートを使い、画面試験は架空データのみで行う。
- 更新時は対象アプリと管理領域を保全し、同期とゲームが終了してから配置する。復元は対応するアプリと管理領域を照合して戻す。Device Studioで起動・遷移・画面を確認し、一時入口を撤去後に設定・認証・17範囲の状態を前後比較する。実機の保全や認証の実ファイルはローカル管理とする。
- 整理結果。両SD・管理領域で `RSYNC_TEST` は見つからなかった。現行の `RCLONE_TEST` は必要なマーカーとして保全した。キャッシュ表示の `GDS B` は一覧を開き直すと消えた。OP-Mの作成記録と一致したダミー試験の送受信10領域を撤去し、復旧用バックアップ・試験設定・用途を断定できない領域は保全した。

## 次期開発

1. **第3段階C — 旧接続先への復帰。** 変更範囲は復帰の選択・照合・確定・回復。アカウントとフォルダーID、保全一覧の整合性、現在のローカルとDrive双方の内容を確定前に照合する。不一致、競合・未反映、アクセス不能は停止する。照合できた場合のみ原子的な切替を許し、処理中断、ローカル変更、Drive変更、旧・新状態の保持を架空データで実証する。既存17範囲、安全停止、自動 resync 禁止、別アカウント禁止、復旧用資産の保護を維持する。
2. **第3段階D — 別Googleアカウント。** 隔離検証、明示承認、状態分離を別PRで扱う。
3. **第4段階 — 保存先管理。第5段階 — 機種追加・自動検出。** 運用改善は Issue 単位で扱う。

[同期結果の表示 #6](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/6) · [接続診断 #7](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/7) · [拡張子 #8](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/8) · [隔離配置・復元 Toolkit #6](https://github.com/enikumaah1988/muos-rg35xxh-toolkit/issues/6)
