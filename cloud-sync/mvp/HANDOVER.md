# GDriveSync 開発引継ぎ

## 現在地

### UI v2 Phase 2 統合・実機受入完了状況（Issue #42 / PR #43 / 次工程 AP-12）

- **対象と承認済み実装範囲（`main` 統合対象 / 本番未導入）**:
  - 関連 Issue: [Issue #42](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/42)（`UX-07` 含む、本番導入・実環境確認待ちのため Open 維持）。
  - 対象 PR: #43（`docs/gdrivesync-phase2-issue42`、実機受入合格 HEAD: `92190903528a0b16637a44d156ffeaa092b2fc3b`、統合前基準 `main`: `7ca10710039c600d5b124e5b83b6feac0ef3ee57`）。
  - 実装・契約正本: [UI-DESIGN-V2-PHASE2-ISSUE42.md](UI-DESIGN-V2-PHASE2-ISSUE42.md) および [UI-V2-PHASE2-TECH-CONTRACT.md](UI-V2-PHASE2-TECH-CONTRACT.md)（`R01〜R14`：実行結果の 8 分類＋未確認/確認中/履歴なし共通判定、`stop_phase` 根拠分離、原因詳細・`X` 技術詳細の分離、`SDL2_ttf` 実幅折返しと `WARN` 色統一、動的ボタン ID 追従・押下持越し抑止、過去履歴の読取専用化と現在状態の完全隔離、`R09` UX-07 ライフサイクル＋4 要素 `(st_ino, st_size, st_mtime_ns, st_dev)` 厳密照合による正常同期中 `pending.json` 警告抑制）。
- **独立レビュー・PC 試験最終判定（2026-12-18 開発統括確定）**:
  - **独立技術レビュー**: 合格（`Critical 0` / `Major 0`）。
  - **独立 UI・UX レビュー**: 合格（`Critical 0` / `Major 0` / PC SDL2 640×480 実描画確認済み）。
  - **PC 試験・回帰試験（`9219090`）**: Windows 11 および WSL2 Ubuntu 双方で関連試験・受入試験（`test-phase2-issue42.py`, `test-home-status.py`, `test-async-sync-ui.py`, `test-sync-results.py`, `test-sync-skip.py`, `test-ui-refresh.py` 等）が合格。
- **AP-10 実機隔離受入試験結果（合格 / 対象 HEAD `9219090`）**:
  - **実施区分**: RG35XX H（`muOS 2606.0 andromeda`）上で隔離試験アプリ（`Drive 試験`、`GDriveSync-Test-9219090.zip` SHA-256 `20f34b951f33c5f7591ba2d6037a8b659e4f727ffd1eb7de52f43842eef87afc`）と `local-lab`（実 `rclone v1.76.0`）を用い、利用者物理操作＋Device Studio 読み取り専用撮影（事前・事後ともに `state_unknown`）で実施。
  - **判定サマリー**: `P2-UT-00〜12` 合格（新規 `Critical 0` / `Major 0`、実機キャプチャ `19/19` 枚確認、CPU 平均差 `-0.54` ポイント、VmRSS 平均差 `-0.30 MiB`・性能退行なし、報告上の新規安全事故なし）。
  - **試験範囲・代替の明記**: `P2-UT-13`（実 Google Drive 隔離試験）は AP-10 対象外として未実施（Phase 1 `UT-06` 合格済み実績を維持、未実施項目を PASS 扱いしない）。また `P2-UT-04` 開始確認画面遷移や `P2-UT-03` 動的ボタン消失・`P2-UT-06` 低レベル競合等の一部ケースは既存 PC 試験（`T12` / `AT-01` / `AT-02` / `AT-05` / `AT-07`）による代替・補完として区分し、独立確認済み評価と報告ベースの受入評価を区別して扱う。
  - **原状復帰確認**: 試験用 3 パス撤去、本番関連 `247/247` ファイル（本番アプリ 18・本番設定 197・テーマ 8・電源 8・一般設定 16・Catalogue 0）の前後 SHA-256 完全一致、残存プロセス非稼働、および利用者による実機アプリ一覧再表示での試験用アイコン消失・通常メニュー維持の最終確認を完了（秘密情報除外済みの詳細ログ・証跡一式はローカル試験資料へ保管）。
- **本番導入の扱い・次工程**:
  - **AP-11 時点では本番配布 ZIP の再生成、実機への本番導入、本番 Google Drive 通信・実データ同期、Issue #42 のクローズはいずれも未実施**。本番導入工程は次工程 **AP-12** として別途承認後に実施する。

### 現在の実機本番稼働基準（第3段階C＋PR #23〜#28 / `0b2a26263187ecb4ed479b851119d8dfee0b5056`）

- PR #23〜#28 は独立レビューの条件付き合格を受けて推奨順序・Merge Commit 方式で `main` へ統合済み（マージコミット: `#23` `1c1f342`、`#24` `0b95336`、`#25` `b20926e`、`#26` `5711f86`、`#27` `f039042`、`#28` `0b2a262`）。最新本番導入に使用した `main` HEAD は `0b2a26263187ecb4ed479b851119d8dfee0b5056`。
- 配布 ZIP（`GDriveSync.zip`、17 ファイル収録）の SHA-256 は `B1B325F4FCB731244AA4649BEB33B6E7789D1395A1AE366D8E31AA939B04E201`。RG35XX H（muOS Andromeda 2606.0）の SD2 `/mnt/sdcard/MUOS/application/google-drive-sync-production/` 配下 17 ファイルの SHA-256 が配布 ZIP と一致することを確認した。
- 導入前バックアップとして、更新前本番アプリ（12 ファイル）を `/mnt/sdcard/.gds-production-before-0b2a262/` に、更新前設定・同期状態（156 ファイル）を `/root/.gds-production-before-0b2a262/google-drive-sync-production/`（権限 `0o700`、認証ファイル `0o600`）に保全した。
- Device Studio による読み取り専用の実機確認では、`muxapp` での選択時専用アイコン表示、アプリ起動と終了後の `muxlaunch` 復帰、ダークテーマ・Noto Sans JP 表示、`本番用メニュー`（`対象機種: 4 / 23 機種`）、`有効な同期対象を確認 (17 件)`、`ストレージ容量`（SD1 空き `47.5 / 49.5 GiB`、SD2 空き `110.8 / 115.3 GiB`）、および `設定` → `接続診断`（`認証状態 接続済み`、`Google Drive に接続できました`）を確認した。
- 起動時に全対応機種自動検出により `profile.json` へ未検証 77 範囲が既定 `OFF` として追加され合計 94 範囲となったが、既存有効 17 範囲（ROM 4・画像 4・説明 1・Pickles 4 コアのセーブ/ステート 8、定義正本は [本番プロファイルの設定例](profile.production.example.json)）は完全に維持された。`result.json`（SHA-256 `3f3ae98f1f7a735e07b0e48071e32cda2e62379d34a10272cdfecdf8e272069f`）は不変、`rclone.conf` は権限 `0o600` で `root_folder_id` / `token` など安定フィールドを維持、`sync.lock` / `pending.json` は存在しない。導入用一時ファイル・スクリーンショットはすべて撤去済みであり、本番実データを用いた同期・設定変更・再認証・強制 `--resync` は実施していない。
- 本導入をもって積極開発フェーズを終了し、**保守改善フェーズ**へ移行する（運用方針は [ルートのAGENTS.md](../../AGENTS.md) 参照）。

### 保守改善第1弾・第2弾の `main` 統合状況（実機本番導入待ち）

- **保守改善第1弾（PR #38 / Issue #31〜#33 / `main`: `6ff7ac98ad8ca924e51ea6a7ac4dbb6da16dfc9d`）**: 承認対象 HEAD `d0fc161f98c3bedcb7bfc7f83962ba09ddafad0e` を `main` へ統合済み（配布 ZIP 生成済み、実機不在のため本番導入は保留）。
- **保守改善第2弾 S1（PR #40 / Issue #36, #39 / `main`: `842bf47810cf6e835b08042e990bbbfeac29b47e`）**: 独立再レビュー合格 HEAD `3b9f8932df7302bdb26cd067e87817e7d8beb0ba` を Merge Commit 方式で `main` へ統合済み（検証済みコードと統合後 `main` の差分ゼロ確認済み）。S2 以降のキャッシュ・Changes API は未着手。
- **最新 `main`（`842bf47`）本番配布 ZIP**: `build-zip.py` により `google-drive-sync-production/` 配下 17 ファイルを生成・照合済み（テスト・`pc_render_check.py`・秘密情報・試験入口は非収録、SHA-256: `0C9BE37394D9863AB5A2D51BB14FB4883F8973A3C54591BDC9E1E6080227A076`）。実機への導入は未実施（実機上の現行本番アプリは引き続き `0b2a262`）。
- **PC 試験結果（`3b9f893` / 統合後コードと一致）**:
  - **回帰試験**: Windows 11（`Python 3.13`, `rclone v1.76.0`）および WSL2 Ubuntu（`Python 3.13.3`, `Linux rclone v1.76.0`, `TMPDIR=/tmp`）双方で関連 9 本（`test-sync-skip.py`, `test-sync-results.py`, `test-ui-refresh.py`, `test-async-sync-ui.py`, `test-destination-return.py`, `test-drive-sync.py`, `test-pickles-apply.py`, `test-pickles-bundle.py`, `test-local-bisync.py`）がすべて PASS。
  - **性能比較（`693f457`・Windows PC 隔離 17 範囲 × 5 回反復ペア計測中央値、性能影響箇所未変更のため `3b9f893` で再利用）**: 無変更 39.188s → 13.555s（-65.4% / 2.89×, rclone 102回 → 34回）、端末側 ROM 変更 38.227s → 15.099s（-60.5% / 2.53×）、Drive 側 ROM 変更 37.669s → 16.636s（-55.8% / 2.26×）、Pickles 変更 37.544s → 15.397s（-59.0% / 2.44×）。※ RG35XX H 実機実測値ではない。
  - **PC 描画検証**: WSL2 ユーザー空間 SDL2 / SDL2_ttf / Noto CJK + `SDL_VIDEODRIVER=dummy` ＋ [`pc_render_check.py`](pc_render_check.py) で代表 3 画面（640×480 PNG）出力を確認（手順は [DEVELOPMENT.md](DEVELOPMENT.md)）。
- **#39 ダッシュボード再設計への引継ぎ契約**:
  - 8 分類（`SCOPE_OUTCOMES`: `synced` / `unchanged` / `pending_apply` / `stopped` / `failed` / `not_run` / `running` / `queued`）、`scopes` 正本の 9 キー `counts`（`waiting` 廃止）、`synced` がファイル変更/転送の有無と同義でない定義、旧形式互換・結果記録障害時の未確認保護を [同期結果分類・集計のデータ契約](SYNC-RESULT-CONTRACT.md) に整理済み。
- **実機未確認事項（実機復帰後の検証対象）**:
  - 第1弾・第2弾統合版（`842bf47`）の RG35XX H への本番導入（事前保全・前後 SHA-256 照合・試験領域非混入確認）。
  - Device Studio による実機画面遷移・設定 2×2 操作・`Noto Sans JP` 実フォント描画・`変更なし（同期省略）`／`反映待ち` 表示の確認。
  - 本番 Google Drive 通信を伴う実環境での S1 所要時間・動作の隔離または別途承認後確認。

### 旧版の本番導入記録（第3段階C初版: `a72503a0cfe82114f2e2d7b4c782f2b1ede81057` / PR #15）

- 参考記録として保持する旧版第3段階C初版（PR #15 / `main` HEAD `a72503a0cfe82114f2e2d7b4c782f2b1ede81057`）の配布 ZIP（12 ファイル収録）SHA-256 は `1A2790391CE9178F66414317E79B25919E64BF9CB26B1642BCF6E600F6FA28AD`。
- 第3段階Bからの更新時バックアップは `/mnt/sdcard/.gds-production-before-a72503a/`（アプリ 12 ファイル）および `/root/.gds-production-before-a72503a/google-drive-sync-production/`（設定・状態 156 ファイル、権限 `0o700` / `0o600`）に保持している。
- 旧版導入時点の実機確認（60 点の実用レベル到達）では、旧 UI 上の `接続確認`・`マイドライブを参照` 表示、SD1（当時空き `47.8 GiB / 49.5 GiB`）・SD2（`110.8 GiB / 115.3 GiB`）表示、`RSYNC_TEST` 非存在および既存 `RCLONE_TEST` 11 件の保全、導入前後で全 156 ファイル中 155 ファイル一致および `rclone.conf` 安定フィールド不変を確認済み。

### 既知の制約（現行本番・共通）

- **端末内排他の適用範囲**: `flock` と `sync.lock` による `auth_transaction` は同一端末内の競合のみを防ぎ、外部端末からの Google Drive 上の変更は防止できない。確定時再照合および次回の手動 `bisync`（自動 `--resync` 禁止）で変更検出・競合保全を行う前提とし、同期操作時は端末ごとに時間を分けて利用する。
- **不一致時の自動調整・手動マージ非対応**: 復帰照合で3者不一致や状態破損を検出した場合は安全停止する。不一致時の安全な復帰手順は後続 Issue 候補として扱う。
- **旧プロファイル移行時の `synced_scopes` 互換**: 第3段階B由来のプロファイルには接続先ごとの `synced_scopes` が未記録のため、最初の切替・更新前は `baseline.json` が存在しない範囲について Drive 側が空である場合のみ未同期として許容する仕様としている。
- **実データ同期試験の未実施**: 第3段階C以降の本番コードによる実アカウント・実データを用いた同期／復帰動作は日常利用または別途承認後の確認対象とする。
- **R08（状態記録先書込不能時）の表示制約**: 状態記録先ディレクトリ全体が書込不能な場合に限り結果画面表示に制約が残る（データ保全・復旧制御には影響しない、今回のリリース非阻害事項として許容）。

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

1. **保守改善フェーズの運用（`0b2a26263187ecb4ed479b851119d8dfee0b5056` 本番導入完了後）**
   - 日常利用を優先し、利用者の指示なしに積極開発を再開しない。
   - 軽微な不具合・改善要望は GitHub Issue に蓄積し、通常の改善項目は一定数がたまった段階で優先順位を付けて一括対応する。
   - データ消失・破損・セキュリティ等の重大な問題は随時対応する。
   - 検証範囲は変更のリスクと影響範囲に応じて決定し、既存検証資産（`verify/pr23-28-integrated` の統合検証結果等）を再利用する。
2. **実装完了済み・本番導入済み Issue（クローズ済み）**
   - [全対応機種拡張 #19](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/19)（PR #23 / `1c1f342`）
   - [同期対象・一括設定 #20](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/20)（PR #24 / `0b95336`）
   - [同期中UI操作分離 #21](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/21)（PR #25 / `b20926e`）
   - [同期結果・履歴表示 #6](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/6)（PR #26 / `5711f86`、既知制約 R08 は非阻害として許容）
   - [メニューUI・UX改善 #17](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/17)（PR #27 / `f039042`）
3. **残存課題・保守改善 Issue（Open / 非阻害事項含む）**
   - [結果・履歴視認性と警告表示改善 #42](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/42)（UI v2 Phase 2 実装・独立技術/UI・UX レビュー合格・AP-10 実機隔離受入完了・PR #43 で `main` 統合、**次工程 AP-12 本番導入・実環境確認待ちのため Open 維持**）。以下の非阻害 Minor 3 件は今回実装対象外とし後続保守改善へ移管（重複 Issue は未作成・必要に応じて後続で個別管理）：
     - `M02-mR1`: 外部同期後の実行結果更新に関する軽微な残課題（単一アプリ起動・自己同期には影響せず手動再取得で解消）。
     - `R2-m03`: 任意エラー原文に含まれる技術情報のさらなる表示整理（範囲詳細のパス/SHA-256 分離および通常導線のサニタイズは実装済み）。
     - `AP10-UX-m01`: 過去結果詳細における現在形・過去形の不一致（現行: `受信データはまだ端末に反映されていません。` → 改善候補: `当時は受信データが端末に反映されていませんでした。`）。
   - [文言・ヘッダー・位置表示整理 #31](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/31)・[設定2×2十字キー移動修正 #32](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/32)・[受信版・反映待ち表示改善 #33](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/33)（保守改善第1弾 PR #38 / `6ff7ac9` で実装・`main` 統合済み、実機本番導入・確認待ちのため Open 維持）
   - [差分同期・同期時間短縮 #36](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/36)（S1 無変更範囲の `bisync` 省略を PR #40 / `842bf47` で `main` 統合済み、実機導入・実測確認待ちのため Open 維持。S2 以降は別段階承認待ち）
   - [ホームダッシュボード改善 #39](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/39)（Phase 1 を PR #41 / `7ca1071`、Phase 2 を PR #43 で `main` 統合済み。契約正本は [UI-V2-PHASE1-TECH-CONTRACT.md](UI-V2-PHASE1-TECH-CONTRACT.md)・[SYNC-RESULT-CONTRACT.md](SYNC-RESULT-CONTRACT.md)）
   - [専用アプリアイコン #16](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/16)（PR #28 / `0b2a262` で GDriveSync 側実装・本番導入および RETRO フォーカス時/アプリ内表示は完了。MONO テーマ実機アイコン確認が未実施のため Open 維持、RETRO 非選択時表示 U07 は [RETRO Issue #17](https://github.com/enikumaah1988/muos-rg35xxh-retro-theme/issues/17) で別管理）
   - [接続エラー案内 #7](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/7)・[拡張子見直し #8](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/8)（未着手）
   - [アプリメニュー重複表示 #22](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/22)（再現待ち保留）
   - その他非阻害・後続保守候補: `S1-m04`（PR #40 独立再レビューで検出された非阻害 Minor 1 件）、R08（状態記録先全体書込不能時の表示制約）、実データ同期・復帰確認、不一致時の手動回復フロー（退避・差分確認・再同期）、Device Studio の `state_unknown` / `UT-SM01` および高速化（[Toolkit #6](https://github.com/enikumaah1988/muos-rg35xxh-toolkit/issues/6) 側で安全管理課題として分離管理）。
4. **第3段階D以降（積極開発の再開指示が出るまで未着手）**
   - 第3段階D（別 Google アカウント）、第4段階（保存先管理）、第5段階（機種追加・自動検出）は別承認後に扱う。
