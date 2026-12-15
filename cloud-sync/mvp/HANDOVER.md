# GDriveSync 開発引継ぎ

## 現在地

- PR #23〜#28 は独立レビューの条件付き合格を受けて推奨順序・Merge Commit 方式で `main` へマージ済み。最新本番導入に使用した `main` HEAD は `0b2a26263187ecb4ed479b851119d8dfee0b5056`（第3段階C初版は `a72503a0cfe82114f2e2d7b4c782f2b1ede81057`）。
- 本番アプリの識別には上記のコミットと配布 ZIP（`GDriveSync.zip`）の SHA-256 `B1B325F4FCB731244AA4649BEB33B6E7789D1395A1AE366D8E31AA939B04E201` を使う。SD2 の `/mnt/sdcard/MUOS/application/google-drive-sync-production/` 配下17ファイルの SHA-256 が配布 ZIP 収録内容と一致することを確認した。
- RG35XX H（muOS Andromeda 2606.0）の SD2 に導入済み（SD1 は `/mnt/mmc`、SD2 は `/mnt/sdcard`）。更新前の本番アプリ（12ファイル）は `/mnt/sdcard/.gds-production-before-0b2a262/` に、本番設定・同期状態（156ファイル）は `/root/.gds-production-before-0b2a262/google-drive-sync-production/`（権限 `0o700`、認証ファイル `0o600`）に保全した（第3段階C時点の `.gds-production-before-a72503a` も維持）。
- 実機確認では Device Studio 経由で本番起動、ダークテーマ・Noto Sans JP 表示、既存17有効範囲維持（`profile.json` に新規検出77範囲を既定 `OFF` として追加し合計94範囲・有効17範囲、`result.json` 不変）、および読み取り専用の Google Drive 接続診断（接続済み）を確認した。本番実データを用いた同期・設定変更・再認証・強制 resync は実施していない。
- PR #23〜#28 の本番導入をもって積極開発フェーズを終了し、**保守改善フェーズ**へ移行する。既存17範囲（ROM 4・画像4・説明1・Pickles 4コアのセーブ/ステート8）の定義正本は [本番プロファイルの設定例](profile.production.example.json)。
- Device Studio で標準アプリメニューの `GDriveSync` 単一入口からの起動・終了、トップメニュー（`本番用メニュー`）、17範囲を含む4機種（ゲームボーイアドバンス・PCエンジン・スーパーファミコン・PlayStation）の `ON` 表示（17/17 有効）、`受信版を反映` の未反映なし表示、アカウント設定の `接続確認`（`認証状態 接続済み`、マスクした OAuth クライアント ID `****9669`、`同期フォルダー Emulator`、`配置 マイドライブ`）、SD1（空き 47.8 GiB / 全体 49.5 GiB）・SD2（空き 110.8 GiB / 全体 115.3 GiB）の容量表示、およびマイドライブ参照画面での `(同期先) Emulator` 表示を確認した。
- 導入前後で `profile.json`・`result.json` および既存17範囲の同期状態ファイル（全156ファイル中155ファイル）の SHA-256 が完全一致した。`rclone.conf`（権限 `0o600`）は読み取り専用の `接続確認`・`マイドライブを参照` 実行時に OAuth の短期 `access_token` / `expiry` のみが自動更新され、`client_id`・`client_secret`・`root_folder_id`・`scope`・`refresh_token` は不変であることを確認した。
- 導入作業用の一時ファイル（`/tmp/gds-stage3c.zip` および `.tmp-stage3c`）は撤去済み。SD カードおよび管理領域に `RSYNC_TEST` は存在せず、既存 `RCLONE_TEST` 11件とゲームデータは保全した。本番同期・同期先変更・復帰確定・再認証・強制 `--resync` は実施していない（実データを用いた同期試験は別途承認とする）。

### 既知の制約（第3段階C本番導入時点）

- **端末内排他の適用範囲**: `flock` と `sync.lock` による `auth_transaction` は同一端末内の競合のみを防ぎ、外部端末からの Google Drive 上の変更は防止できない。確定時再照合および次回の手動 `bisync`（自動 `--resync` 禁止）で変更検出・競合保全を行う前提とし、同期操作時は端末ごとに時間を分けて利用する。
- **不一致時の自動調整・手動マージ非対応**: 復帰照合で3者不一致や状態破損を検出した場合は安全停止する。不一致時の安全な復帰手順は後続 Issue 候補として扱う。
- **旧プロファイル移行時の `synced_scopes` 互換**: 第3段階B由来のプロファイルには接続先ごとの `synced_scopes` が未記録のため、最初の切替・更新前は `baseline.json` が存在しない範囲について Drive 側が空である場合のみ未同期として許容する仕様としている。
- **実データ同期試験の未実施**: 第3段階C本番コードによる実アカウント・実データを用いた同期／復帰動作は別途承認後の検証対象とする。
- **UI・識別性の改善課題**: 専用アプリアイコン（[#16](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/16)）やメニュー UI・UX 改善（[#17](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/17)）は今後の Issue ベース改善対象とする。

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

## 今後の保守・改善方針

1. **保守改善フェーズ（`0b2a26263187ecb4ed479b851119d8dfee0b5056` 本番導入完了後）。**
   - 日常利用を優先し、利用者の指示なしに積極開発を再開しない。
   - 軽微な不具合・改善要望は GitHub Issue に蓄積し、通常の改善項目は一定数がたまった段階で一括対応する。
   - データ消失・破損・セキュリティ等の重大な問題は随時対応する。
   - 検証範囲は変更のリスクと影響範囲に応じて決定し、既存検証資産（`verify/pr23-28-integrated` の統合検証結果等）を再利用する。
2. **許容済みの既知の残存課題（今回のリリース非阻害）。**
   - R08: 状態記録先ディレクトリ全体が書込不能になった場合の表示上の制約。
   - U07: RETRO テーマでの未選択時専用アイコン表示（[RETRO Issue #17](https://github.com/enikumaah1988/muos-rg35xxh-retro-theme/issues/17) で管理）。
   - MONO テーマ実機アイコン確認、Device Studio のさらなる高速化、PC 側 SDL2 実描画検証環境、不一致時の手動回復フロー（退避・差分確認・再同期）。
3. **第3段階D — 別Googleアカウント。** 隔離検証、明示承認、状態分離を別PRで扱う（現時点では未着手）。
4. **第4段階 — 保存先管理。第5段階 — 機種追加・自動検出。**

[専用アプリアイコン #16](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/16) · [メニューUI・UX改善 #17](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/17) · [同期結果の表示 #6](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/6) · [接続診断 #7](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/7) · [拡張子 #8](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/8) · [隔離配置・復元 Toolkit #6](https://github.com/enikumaah1988/muos-rg35xxh-toolkit/issues/6)
